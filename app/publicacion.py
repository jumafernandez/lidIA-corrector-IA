"""El correo y la nota al campus de un examen con hora de cierre, cuando cierra.

En esos exámenes la devolución trae las respuestas esperadas, así que espera a que terminen
para todo el mundo (`publicacion_diferida`, en `db.py`). Lo que queda firme antes no puede
salir en ese momento: contárselo a una persona es contárselo a las que siguen rindiendo. Se
anota en la tabla `por_publicar`, y se manda desde acá cuando el examen cerró.

Llega por dos lados: lo que el equipo docente valida antes del cierre, y los exámenes que no
llevan revisión docente. Estos se anotan siempre, aunque se firmen con el examen ya cerrado
—se terminó el tiempo, o alguien cargó después una hoja en papel—: ahí no hay nadie que
apriete «validar», y sin esto les llegaría solo a quienes entregaron temprano.

Tres reglas explican el módulo:

1. **Cada cosa va por separado.** Una fila es el correo de una persona, o su nota al campus.
   Se borra cuando salió; si falló, se reintenta en la corrida siguiente, sin repetirle nada
   a quien ya lo recibió.
2. **No se insiste para siempre.** Una casilla que rebota no va a andar por probar una vez
   más, y un correo de un examen que cerró hace semanas ya no avisa nada: la devolución está
   a la vista desde el cierre.
3. **Nadie recibe un correo de madrugada.** Lo de un examen que cierra a las 23:59 sale a la
   mañana siguiente.

Sale con la misma tarea periódica que los demás avisos: `python -m app.avisos`.
"""
import logging
from datetime import datetime, timedelta

from . import emailer, lti, lti_storage
from .db import (AR_TZ, fecha_corta, first_name, get_assignment, get_db, get_edition, grupo_de,
                 miembros_de, momento_cierre, publicacion_diferida)

log = logging.getLogger("lidia.publicacion")

# Franja en la que sale, hora de Buenos Aires: la misma de los avisos por novedad.
HORA_DESDE, HORA_HASTA = 7, 21

# Con una corrida por hora son casi dos días de intentos: alcanza para un corte largo del
# servidor de correo o del campus.
INTENTOS = 24

# Días en que ya no sale, contados desde el cierre o desde que quedó firme, lo último que haya
# pasado: un examen en papel se puede cargar semanas después. Importa sobre todo donde la tarea
# periódica se prende tarde: sin esto, la primera corrida mandaría de golpe todos los viejos.
VENCE_DIAS = 7


def anotar(db, submission_id: int, personas, nota) -> None:
    """Deja anotado qué hay que mandarle a cada persona cuando el examen cierre."""
    cosas = ("correo",) if nota is None else ("correo", "campus")
    db.executemany(
        "INSERT INTO por_publicar (submission_id, user_id, que) VALUES (?, ?, ?)",
        [(submission_id, p["id"], que) for p in personas for que in cosas])


def olvidar(db, submission_id: int) -> None:
    """Lo anotado de esta entrega ya no corre: se reabrió, o se volvió a validar."""
    db.execute("DELETE FROM por_publicar WHERE submission_id = ?", (submission_id,))


def _mandar(f, assignment, course, grupal: bool) -> tuple[bool, bool, str]:
    """Manda una cosa a una persona. Devuelve (salió, hay que reintentar, cómo quedó).

    Nunca lanza: un error inesperado con una persona no puede dejar sin nada a las que siguen.
    """
    try:
        if f["que"] == "correo":
            salio, detalle = emailer.enviar(f["email"], emailer.devolucion_aprobada(
                first_name(f["full_name"]), course, assignment, f["final_feedback_md"], f["nota"],
                grupal=grupal, revisada=bool(f["reviewed_by"])))
            # Sin dirección cargada no hay qué reintentar.
            return salio, not salio and bool(f["email"]), detalle
        servicio = lti.habilitado() and lti_storage.servicios_de_instancia(f["assignment_id"])
        if not servicio:
            return False, False, "la instancia no está vinculada al campus"
        estado, detalle = lti.mandar_nota(servicio, f["user_id"], f["nota"])
        return estado in ("registrada", "sin_confirmar"), estado == "error", estado.replace("_", " ") + detalle
    except Exception:  # noqa: BLE001
        log.exception("%s, %s de %s: error inesperado", assignment["name"], f["que"], f["full_name"])
        return False, True, "error inesperado: se reintenta en la próxima corrida"


def _corresponde(f, assignment, ahora: datetime, en_hora: bool) -> tuple[bool | None, str]:
    """(True, "") si sale ahora; False si todavía no; None si ya no va a salir."""
    cierre = momento_cierre(assignment)
    if publicacion_diferida(assignment):
        return False, f"espera al cierre, el {fecha_corta(cierre)}"
    desde = max(cierre[:10], (f["reviewed_at"] or "")[:10])
    if desde and desde < (ahora.date() - timedelta(days=VENCE_DIAS)).isoformat():
        return None, f"está publicada hace más de {VENCE_DIAS} días: ya no se manda"
    if f["intentos"] >= INTENTOS:
        return None, f"no salió en {INTENTOS} intentos: no se insiste más"
    if not en_hora:
        return False, f"fuera de la franja de envío ({HORA_DESDE} a {HORA_HASTA} h)"
    return True, ""


def correr(dry_run: bool = False, forzar: bool = False, solo: str = "",
           ahora: datetime | None = None) -> list[dict]:
    """Manda lo que esperaba a un examen que ya cerró. Devuelve qué pasó con cada cosa.

    `forzar` saltea la hora, y nada más que la hora, y solo si además viene `solo`: igual que
    en los recordatorios, probar con una persona no puede escribirle a toda una cursada.
    """
    ahora = ahora or datetime.now(AR_TZ)
    en_hora = HORA_DESDE <= ahora.hour < HORA_HASTA or bool(forzar and solo)
    with get_db() as db:
        filas = db.execute(
            "SELECT p.*, u.login, u.full_name, u.email, s.user_id AS entrego, s.assignment_id,"
            "       s.final_feedback_md, s.nota, s.reviewed_by, s.reviewed_at"
            "  FROM por_publicar p"
            "  JOIN users u ON u.id = p.user_id"
            "  JOIN submissions s ON s.id = p.submission_id AND s.status = 'aprobada'"
            " ORDER BY p.submission_id, u.apellido, u.nombre, p.que DESC").fetchall()

    salida = []
    for f in filas:
        if solo and f["login"] != solo:
            continue
        clave = (f["submission_id"], f["user_id"], f["que"])
        with get_db() as db:
            assignment = get_assignment(db, f["assignment_id"])
            course = get_edition(db, assignment["edition_id"])
            grupo = grupo_de(db, f["entrego"], assignment["id"])
            grupal = bool(grupo) and len(miembros_de(db, grupo["id"])) > 1
        va, motivo = _corresponde(f, assignment, ahora, en_hora)
        fila = {"nombre": f["full_name"], "instancia": assignment["name"], "que": f["que"],
                "enviado": False, "motivo": motivo or "sale en esta corrida"}
        salida.append(fila)
        if dry_run or va is False:
            continue

        if va:
            # El intento se cuenta antes de mandar, y con la base ya cerrada durante el envío.
            # Así, si dos corridas se pisan o la entrega se reabrió recién, no sale dos veces.
            with get_db() as db:
                if not db.execute(
                        "UPDATE por_publicar SET intentos = intentos + 1 WHERE submission_id = ?"
                        " AND user_id = ? AND que = ? AND intentos = ?",
                        (*clave, f["intentos"])).rowcount:
                    fila["motivo"] = "ya no estaba pendiente"
                    continue
            fila["enviado"], reintentar, fila["motivo"] = _mandar(f, assignment, course, grupal)
            if reintentar:
                continue
        else:
            log.warning("%s, %s de %s: %s", assignment["name"], f["que"], f["full_name"], motivo)
        with get_db() as db:
            db.execute("DELETE FROM por_publicar WHERE submission_id = ? AND user_id = ? AND que = ?",
                       clave)
    return salida

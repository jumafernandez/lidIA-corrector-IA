"""Aviso por correo del estado de las cursadas, para el equipo docente.

El inicio ya muestra lo que hay para hacer —las definitivas por revisar y las instancias
que siguen recibiendo entregas—, pero eso solo lo ve quien entra. Y el momento
en que más hace falta mirarlo es justo cuando nadie entra: la cursada terminó, las clases
se acabaron, y el plazo de entrega sigue corriendo semanas más.

Esto manda ese mismo panorama por correo, con la frecuencia que cada docente eligió.

Tres reglas que explican casi todo el módulo:

1. **Si no hay nada, no se escribe.** Ni en «diario» ni en «semanal». Un correo que dice
   «está todo al día» enseña a ignorar el correo, y el día que traiga algo importante va a
   terminar archivado con los demás sin abrirse.
2. **La frecuencia es un techo, no una cita.** «Diario» significa como mucho uno por día;
   «semanal», como mucho uno por semana. Si no pasó nada, no llega nada.
3. **Nadie recibe un correo de madrugada.** El disparador corre seguido, pero los envíos
   salen solo dentro de la franja en la que alguien podría llegar a hacer algo al respecto.

Se dispara desde afuera —`python -m app.avisos`, una vez por hora— porque la aplicación es
un servidor web y nada más: no tiene reloj propio ni conviene que lo tenga. El `--dry-run`
dice a quién le escribiría y por qué, sin mandar nada.
"""
import argparse
import hashlib
import logging
import sys
from datetime import datetime, timedelta, timezone

from . import cierre, emailer, publicacion, recordatorios
from .db import AR_TZ, fecha_corta, get_db, init_db, momento_cierre, periodo_sql

log = logging.getLogger("lidia.avisos")

# Qué puede elegir cada docente, y cuántas horas tienen que pasar como mínimo entre dos
# correos suyos. «novedades» no es una frecuencia sino un disparo por cambio, pero igual
# lleva un piso: el día del vencimiento entran varias entregas seguidas y nadie quiere seis
# correos en una tarde.
FRECUENCIAS = {
    "nunca": {"rotulo": "No me escribas", "horas": None, "frase": "nunca",
              "detalle": "El estado lo mirás vos al entrar."},
    "novedades": {"rotulo": "Solo cuando hay novedades", "horas": 6,
                  "frase": "solo cuando haya novedades",
                  "detalle": "Cuando entra una entrega nueva o cambia algo. Nunca dos"
                             " correos en menos de 6 horas."},
    "diario": {"rotulo": "Un resumen por día", "horas": 20,
               "frase": "como mucho una vez por día, al cierre del día",
               "detalle": "Al cierre del día, y solo si hay algo pendiente."},
    # 156 h son seis días y medio, no siete: con siete justos, la corrida del séptimo día
    # caería unos minutos antes de cumplirlos y el aviso se correría un día en cada vuelta
    # hasta desarmar la cadencia. Con medio día de margen cae siempre en el mismo día.
    "semanal": {"rotulo": "Un resumen por semana", "horas": 156,
                "frase": "como mucho una vez por semana, al cierre del día",
                "detalle": "Al cierre del día, una vez por semana, y solo si hay algo"
                           " pendiente."},
}

# Franja en la que puede salir un aviso por novedad, hora de Buenos Aires. Fuera de eso no
# hay nada que alguien pueda hacer con lo que el correo cuenta.
HORA_DESDE, HORA_HASTA = 7, 21

# Los resúmenes salen al cierre del día. Dos razones: el servidor de correo es el de toda
# la universidad y a esa hora está descargado, y lo que llegó durante la jornada ya está
# todo contado, así que el resumen no queda viejo a media mañana. La ventana de tres horas
# no es laxitud: si la corrida de las 20 se pierde —la máquina apagada, un corte—, el aviso
# del día saldría recién mañana. Con la ventana sale una hora más tarde y se reacomoda solo.
#
# Al estudiantado le corresponde la hora opuesta: un recordatorio de vencimiento sirve a
# primera hora, con el día por delante para entregar. Eso vive en `recordatorios.py`.
HORA_RESUMEN, VENTANA_RESUMEN = 20, 3


def _cond(col: str, ids) -> tuple[str, list]:
    """Condición de alcance. None = coordinación (ve todo); lista vacía = nada."""
    if ids is None:
        return "1 = 1", []
    if not ids:
        return "1 = 0", []
    return f"{col} IN ({','.join('?' * len(ids))})", list(ids)


def pendientes_de(db, ids):
    """Devoluciones finales que esperan la firma de alguien. El trabajo real.

    La usa también el inicio: la cifra que dice el correo y la que se ve al entrar tienen
    que salir de la misma consulta, o alguna de las dos va a estar mintiendo.
    """
    filtro, args = _cond("a.edition_id", ids)
    return db.execute(
        f"""SELECT s.id, s.created_at, u.full_name AS alumno, a.name AS instancia,
                   c.name AS materia, {periodo_sql('ed')} AS periodo, s.error
              FROM submissions s
              JOIN users u ON u.id = s.user_id
              JOIN assignments a ON a.id = s.assignment_id
              JOIN course_editions ed ON ed.id = a.edition_id
              JOIN courses c ON c.id = ed.course_id
             WHERE {filtro} AND s.kind = 'final' AND s.status = 'pendiente'
             ORDER BY s.created_at""", args).fetchall()


def empezadas(db, donde: str, args, hoy: str) -> list:
    """Las instancias que cumplen `donde`, cada una con su cursada. Primero la que cierra antes.

    Las que todavía no empezaron quedan afuera: «29 sin entregar» en algo que nadie puede
    entregar aún no dice nada. Si ya hay alguna entrega, empezó, diga lo que diga la fecha.
    """
    return db.execute(
        f"""SELECT a.*, ed.fecha_fin, c.name AS materia, {periodo_sql('ed')} AS periodo
              FROM assignments a
              JOIN course_editions ed ON ed.id = a.edition_id
              JOIN courses c ON c.id = ed.course_id
             WHERE {donde} AND a.active = 1
                   AND ((COALESCE(ed.fecha_inicio, '') <= ?
                         AND substr(COALESCE(a.fecha_apertura, ''), 1, 10) <= ?)
                        OR EXISTS (SELECT 1 FROM submissions s WHERE s.assignment_id = a.id))
             ORDER BY COALESCE(NULLIF(a.fecha_cierre, ''), '9999'), a.id""",
        (*args, hoy, hoy)).fetchall()


def abiertas_de(db, ids, hoy: str) -> list[dict]:
    """Instancias que todavía reciben entregas y donde falta gente por entregar.

    Una sola regla, a propósito. Cubre lo que está por vencer y también lo que quedó
    abierto después de que la cursada terminó, que es el caso que no avisa nadie: el plazo
    sigue corriendo, el equipo docente ya desconectó, y la entrega llega a una casilla que
    nadie mira. Lo que ya entregó todo el mundo no aparece: no hay nada que hacer ahí.
    """
    filtro, args = _cond("a.edition_id", ids)
    filas = empezadas(
        db, f"{filtro} AND ed.active = 1 AND a.requiere_revision = 1"
            " AND (COALESCE(a.fecha_cierre, '') = '' OR a.fecha_cierre >= ?)", (*args, hoy), hoy)
    filas = [{**dict(f), **avance(db, f)} for f in filas]
    return [f for f in filas if f["definitiva"] < f["total"]]


def avance(db, assignment) -> dict:
    """Cómo viene una entrega: cuántas personas presentaron la definitiva, cuántas van por una
    versión preliminar, a cuántas se les reabrió y la tienen que volver a presentar, y cuántas
    no entregaron nada. Las cuatro suman `total`, el estudiantado al que le corre el plazo.

    `por_revisar` va aparte: son las definitivas que esperan al equipo docente, contadas por
    entrega, porque eso es lo que hay para corregir.

    Son los números de la pantalla de entregas, del inicio y del correo al equipo docente. El
    estado de cada persona lo dice `recordatorios.que_falta`, para que tampoco se contradigan
    con el correo que recibe el estudiantado: en un trabajo grupal, lo que entrega uno vale
    para todo el grupo.
    """
    personas = recordatorios.cursantes(db, assignment["edition_id"])
    cuenta = {"total": len(personas), "definitiva": 0, "preliminar": 0, "reentrega": 0, "nada": 0}
    for u in personas:
        falta = recordatorios.que_falta(db, u["id"], assignment)
        cuenta["definitiva" if not falta else "reentrega" if falta["reabierta"]
               else "preliminar" if falta["preliminares"] else "nada"] += 1
    cuenta["por_revisar"] = db.execute(
        "SELECT COUNT(*) AS n FROM submissions WHERE assignment_id = ? AND kind = 'final'"
        " AND status = 'pendiente'", (assignment["id"],)).fetchone()["n"]
    return cuenta


def en_numeros(a: dict) -> list[tuple[int, str]]:
    """(8, «solo con preliminar»), (4, «con definitiva»), (17, «sin entregar»): las mismas
    palabras en las tres partes.

    En un examen no hay versiones preliminares, así que no se nombran; las reentregas, cuando
    hay alguna.
    """
    return [(n, rotulo) for n, rotulo, va in (
        (a["preliminar"], "solo con preliminar", a["max_practicas"]),
        (a["definitiva"], "con definitiva", True),
        (a["nada"], "sin entregar", True),
        (a["reentrega"], "con reentrega pendiente", a["reentrega"]),
    ) if va]


def panorama(db, user, ahora: datetime | None = None) -> dict:
    """Lo que este docente tendría para hacer hoy, con sus cursadas y no con todas."""
    from .db import teacher_edition_ids
    ahora = ahora or datetime.now(AR_TZ)
    ids = teacher_edition_ids(db, user)
    # Qué cursadas suyas se cerraron solas desde la última vez que se le escribió. A quien
    # nunca recibió un aviso se le cuentan las de la última semana: no tiene sentido
    # estrenar la función contándole cierres de hace meses.
    desde = (user["aviso_ultimo"] or "").strip() or (
        ahora - timedelta(days=7)).isoformat(timespec="minutes")
    return {
        "pendientes": pendientes_de(db, ids),
        "abiertas": abiertas_de(db, ids, ahora.date().isoformat()),
        "cerradas": cierre.cerradas_desde(db, ids, desde),
    }


def hay_algo(p: dict) -> bool:
    return bool(p["pendientes"] or p["abiertas"] or p["cerradas"])


def firma(p: dict) -> str:
    """Resumen estable de lo informado, para saber si hubo novedades desde el último aviso.

    Entra el recuento de entregas y no solo los identificadores: una entrega nueva en una
    instancia abierta es una novedad aunque todavía no haya nada por revisar.
    """
    if not hay_algo(p):
        return ""
    partes = [f"p{r['id']}" for r in p["pendientes"]]
    partes += [f"a{r['id']}:{r['definitiva']}/{r['total']}" for r in p["abiertas"]]
    partes += [f"c{r['id']}" for r in p["cerradas"]]
    return hashlib.sha256("|".join(partes).encode("utf-8")).hexdigest()[:16]


def _desde_iso(valor: str):
    """Un timestamp guardado por nosotros, como datetime con zona. None si no se entiende."""
    try:
        d = datetime.fromisoformat((valor or "").strip())
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=AR_TZ)


def toca(user, p: dict, ahora: datetime) -> tuple[bool, str]:
    """¿Le corresponde un aviso ahora? Devuelve (sí/no, por qué), que es lo que informa
    el `--dry-run`: un «no» sin motivo obliga a leer el código para entenderlo."""
    frec = (user["aviso_frecuencia"] or "nunca").strip()
    if frec not in FRECUENCIAS or frec == "nunca":
        return False, "no pidió avisos"
    if not (user["email"] or "").strip():
        return False, "no tiene correo cargado"
    if not hay_algo(p):
        return False, "no hay nada para contar"

    # Cada frecuencia tiene su momento: la novedad vale cuando se puede hacer algo con
    # ella, el resumen cuando el día ya está cerrado.
    if frec == "novedades":
        if not HORA_DESDE <= ahora.hour < HORA_HASTA:
            return False, f"fuera de la franja de envío ({HORA_DESDE} a {HORA_HASTA} h)"
    elif not HORA_RESUMEN <= ahora.hour < HORA_RESUMEN + VENTANA_RESUMEN:
        return False, (f"los resúmenes salen al cierre del día, desde las {HORA_RESUMEN} h")

    minimo = FRECUENCIAS[frec]["horas"]
    anterior = _desde_iso(user["aviso_ultimo"])
    if anterior:
        horas = (ahora - anterior).total_seconds() / 3600
        if horas < minimo:
            return False, f"el último salió hace {horas:.0f} h y el mínimo es {minimo} h"
    if frec == "novedades" and firma(p) == (user["aviso_firma"] or "").strip():
        return False, "sin novedades desde el último aviso"
    return True, f"corresponde ({FRECUENCIAS[frec]['frase']})"


# ------------------------------------------------------------------ redacción

def _espera(created_at: str, ahora: datetime) -> int:
    """Días que lleva esperando una entrega, de almanaque: la de anoche no es «de hoy». Las
    fechas se guardan en UTC."""
    d = _desde_iso((created_at or "").replace(" ", "T"))
    if not d:
        return 0
    if d.tzinfo is AR_TZ or d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max(0, (ahora.date() - d.astimezone(AR_TZ).date()).days)


# Plazo que cierra dentro de esta cantidad de días: ahí ya no alcanza con saberlo, hay que
# decidir si se recuerda, si se extiende o si se deja cerrar.
INMINENTE = 7


def resumen(p: dict, ahora: datetime) -> dict:
    """El correo en forma de tablero: lo que espera revisión y los números de cada entrega
    abierta, que son los de las tarjetas de la pantalla de entregas.

    Deliberadamente no lleva la lista de quién entregó qué. El correo avisa que hay algo
    y qué tan apurado es; el detalle se mira entrando, que es donde además se puede hacer
    algo al respecto. Un correo que repite la pantalla entera obliga a leerlo dos veces.
    """
    hoy = ahora.date()
    abiertas = []
    for r in p["abiertas"]:
        cursada, fin = f"{r['materia']} {r['periodo']}", (r["fecha_fin"] or "").strip()[:10]
        if fin and fin < hoy.isoformat():
            cursada += f", terminada el {fecha_corta(fin)}"
        vence = recordatorios.vencimiento(r)
        dias = (vence[0] - hoy).days if vence else None
        # El correo sale a la noche: un examen de hoy a la tarde ya cerró.
        cerro = bool(vence) and momento_cierre(r) < ahora.strftime("%Y-%m-%dT%H:%M")
        abiertas.append({
            "instancia": r["name"], "cursada": cursada, "total": r["total"],
            "definitiva": r["definitiva"], "numeros": en_numeros(r),
            "apremia": dias is not None and dias <= INMINENTE and not cerro,
            "cuando": ("sin fecha de cierre" if dias is None else "cerró hoy" if cerro
                       else "cierra hoy" if dias <= 0
                       else "cierra mañana" if dias == 1 else f"cierra en {dias} días" if dias <= INMINENTE
                       else f"cierra el {fecha_corta(vence[0].isoformat())}"),
        })
    return {
        "por_revisar": len(p["pendientes"]),
        "espera_max": max((_espera(r["created_at"], ahora) for r in p["pendientes"]), default=0),
        "abiertas": abiertas,
        "cerradas": [{"cursada": f"{r['materia']} {r['periodo']}",
                      "cuando": fecha_corta((r["cerrada_at"] or "")[:10])} for r in p["cerradas"]],
    }


# ------------------------------------------------------------------ ejecución

def correr(dry_run: bool = False, forzar: bool = False, solo: str = "") -> list[dict]:
    """Recorre al equipo docente y manda lo que corresponda. Devuelve qué pasó con cada uno."""
    salida = []
    ahora = datetime.now(AR_TZ)
    with get_db() as db:
        # Antes de mirar nada: las cursadas terminadas se cierran solas. Va primero a
        # propósito, para que el resumen no nombre como abierta una instancia de una
        # cursada que en esta misma corrida se dio por terminada.
        if not dry_run:
            cerradas = cierre.cerrar(db, ahora)
            # Se guarda acá y después de cada marca, no todo junto al final: mientras
            # quede algo sin guardar nadie más puede escribir en la base, y lo que sigue es
            # una llamada de red por persona. Con un servidor de correo lento, a quien
            # estuviera entregando en ese momento le fallaba la entrega.
            db.commit()
            if cerradas:
                log.info("Cursadas cerradas en esta corrida: %s",
                         ", ".join(c["cursada"] for c in cerradas))
        else:
            cerradas = cierre.candidatas(db, ahora.date().isoformat())
            for c in cerradas:
                log.info("Se cerraría sola: %s (último vencimiento %s) - no se tocó:"
                         " --dry-run", c["cursada"], c["ultima"])

        cond = "AND login = ?" if solo else ""
        args = (solo,) if solo else ()
        gente = db.execute(
            "SELECT * FROM users WHERE role IN ('admin', 'docente') AND active = 1"
            f" {cond} ORDER BY apellido, nombre", args).fetchall()

        for user in gente:
            p = panorama(db, user)
            va, motivo = toca(user, p, ahora)
            if forzar and not va and hay_algo(p) and (user["email"] or "").strip():
                va, motivo = True, f"forzado (si no: {motivo})"
            fila = {"login": user["login"], "nombre": user["full_name"],
                    "email": user["email"] or "", "enviado": False, "motivo": motivo,
                    "pendientes": len(p["pendientes"]), "abiertas": len(p["abiertas"])}
            if not va:
                salida.append(fila)
                continue

            # El nombre de pila ya viene separado en la base desde que apellido y nombre
            # son dos columnas; no hay que adivinar dónde cortar el nombre completo.
            mensaje = emailer.aviso_estado(user["nombre"], resumen(p, ahora),
                                           emailer.url_absoluta("/"))
            if dry_run:
                fila["motivo"] = f"{motivo} - no se envió: --dry-run"
                fila["asunto"] = mensaje[0]
                salida.append(fila)
                continue

            ok, detalle = emailer.enviar(user["email"], mensaje)
            fila["enviado"] = ok
            fila["motivo"] = detalle
            if ok:
                # La marca se guarda solo si el correo salió: si el servidor de correo está
                # caído, el aviso tiene que volver a intentarse en la corrida siguiente y no
                # perderse porque quedó anotado como mandado.
                db.execute(
                    "UPDATE users SET aviso_ultimo = ?, aviso_firma = ? WHERE id = ?",
                    (ahora.isoformat(timespec="minutes"), firma(p), user["id"]))
                db.commit()
            salida.append(fila)
    return salida


def _docentes(args) -> None:
    filas = correr(dry_run=args.dry_run, forzar=args.forzar, solo=args.solo)
    enviados = [f for f in filas if f["enviado"]]
    for f in filas:
        if args.verbose or f["enviado"] or "--dry-run" in f["motivo"]:
            marca = "->" if f["enviado"] or "--dry-run" in f["motivo"] else "  "
            print(f"{marca} {f['nombre']} <{f['email'] or 'sin correo'}>: "
                  f"{f['pendientes']} por revisar, {f['abiertas']} abiertas - {f['motivo']}")
    if not args.dry_run:
        print(f"{len(enviados)} aviso(s) enviado(s) de {len(filas)} docente(s) revisado(s).")


def _estudiantes(args) -> None:
    filas = recordatorios.correr(dry_run=args.dry_run, forzar=args.forzar, solo=args.solo)
    if args.dry_run:
        for linea in recordatorios.informe(filas):
            print(f"Recordatorio de {linea}")
        if not filas:
            print("Recordatorios al estudiantado: ninguna instancia abierta los tiene prendidos.")
    for f in filas:
        if args.verbose or f["enviado"]:
            print(f"{'->' if f['enviado'] else '  '} {f['nombre']} <{f['email'] or 'sin correo'}>:"
                  f" {f['item']['instancia']} - {f['motivo']}")
    if not args.dry_run:
        print(f"{sum(f['enviado'] for f in filas)} recordatorio(s) enviado(s) al estudiantado.")


def _publicaciones(args) -> None:
    filas = publicacion.correr(dry_run=args.dry_run, forzar=args.forzar, solo=args.solo)
    for f in filas:
        if args.verbose or args.dry_run or f["enviado"]:
            print(f"{'->' if f['enviado'] else '  '} {f['nombre']}: devolución de {f['instancia']},"
                  f" {f['que']} - {f['motivo']}")
    if not args.dry_run:
        print(f"{sum(f['enviado'] for f in filas)} envío(s) de exámenes que ya cerraron.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m app.avisos",
        description="Manda a cada docente el estado de sus cursadas, según lo que eligió, le"
                    " recuerda el cierre a quien todavía no entregó, y manda las devoluciones"
                    " de examen que esperaban el cierre.")
    ap.add_argument("--dry-run", action="store_true",
                    help="dice qué haría y a quién, sin mandar ni anotar nada")
    ap.add_argument("--forzar", action="store_true",
                    help="ignora la frecuencia y la franja horaria; para probar. Al"
                         " estudiantado lo alcanza solo si además se usa --solo")
    ap.add_argument("--solo", default="", metavar="USUARIO",
                    help="un solo usuario, por su login")
    ap.add_argument("--verbose", action="store_true", help="una línea por persona")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    init_db()
    # Cada parte por su lado: que falle una no puede dejar a la otra sin salir. El código de
    # salida igual lo cuenta, para que systemd marque la corrida como fallida y se vea.
    fallo = 0
    for parte in (_docentes, _estudiantes, _publicaciones):
        try:
            parte(args)
        except Exception:  # noqa: BLE001
            log.exception("Falló una parte de la corrida de avisos (%s)", parte.__name__)
            fallo = 1
    return fallo


if __name__ == "__main__":
    raise SystemExit(main())

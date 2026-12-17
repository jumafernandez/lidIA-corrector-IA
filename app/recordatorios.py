"""Recordatorio de vencimiento, por correo, a quien todavía no entregó.

El plazo de una entrega se ve al entrar. Pero quien se está por quedar afuera es justamente
quien no entra, y hasta acá se enteraba de que el plazo había vencido después de que venciera.

Cuatro reglas explican casi todo el módulo:

1. **Solo a quien le falta.** Lo que cuenta es la entrega definitiva: quien presentó
   versiones preliminares y no marcó ninguna como definitiva todavía no entregó, y es a
   quien más le sirve enterarse. En un trabajo grupal, la definitiva de cualquiera es la de
   todo el grupo.
2. **Una sola vez por vencimiento.** No insiste. Si el equipo docente corre la fecha, la
   nueva es otro vencimiento y se avisa una vez más.
3. **A primera hora**, con el día por delante para hacer algo al respecto.
4. **Lo deciden dos personas.** El equipo docente, en cada instancia: si corresponde
   recordarla y con cuántos días. Y cada estudiante, desde su cuenta: si los quiere recibir.
   Viene prendido en los dos lados, porque a quien se le pasa una fecha tampoco se le
   ocurre ir a prender un recordatorio. La excepción son las instancias que ya existían
   cuando esto se instaló: quedan apagadas hasta que el equipo docente las prenda.

Sale con la misma tarea periódica que los avisos al equipo docente: `python -m app.avisos`.
"""
import logging
from datetime import date, datetime, timedelta

from . import emailer
from .db import (AR_TZ, fecha_corta, final_activa, get_db, grupo_de, miembros_de,
                 momento_apertura, momento_cierre, periodo_sql, practicas_usadas)

log = logging.getLogger("lidia.recordatorios")

# Con cuántos días de anticipación se puede pedir, para la ficha de la instancia.
DIAS = {
    0: "No mandar",
    1: "1 día antes",
    2: "2 días antes",
    3: "3 días antes",
    5: "5 días antes",
    7: "Una semana antes",
}
POR_DEFECTO = 3

# Salen a las 7, hora de Buenos Aires. La ventana es la misma red que tienen los resúmenes
# del equipo docente: si la corrida de las 7 se pierde o el correo está caído, se reintenta
# en las dos siguientes en vez de esperar al otro día.
HORA, VENTANA = 7, 3

SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def leer_dias(valor, por_defecto: int = POR_DEFECTO) -> int:
    """Lo que vino del formulario, si es una de las opciones; si no, lo que ya había."""
    try:
        n = int(valor)
    except (TypeError, ValueError):
        return por_defecto
    return n if n in DIAS else por_defecto


def vencimiento(assignment) -> tuple[date, str] | None:
    """(último día para entregar, hora de ese día). None sin fecha, o si no se entiende.

    Un cierre cargado a las 00:00 del 28 vence, para cualquiera, el 27 a la medianoche.
    Escribirle a alguien «cierra el 28» lo dejaría afuera creyendo que tenía todo ese día.
    """
    try:
        cierre = datetime.strptime(momento_cierre(assignment)[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    if (cierre.hour, cierre.minute) == (0, 0):
        return (cierre - timedelta(days=1)).date(), "24:00"
    return cierre.date(), cierre.strftime("%H:%M")


def instancias(db, ahora: datetime) -> list[dict]:
    """Las que hoy reciben entregas, tienen fecha de cierre y llevan recordatorio."""
    filas = db.execute(
        f"""SELECT a.*, c.name AS materia, {periodo_sql('ed')} AS periodo
              FROM assignments a
              JOIN course_editions ed ON ed.id = a.edition_id
              JOIN courses c ON c.id = ed.course_id
             WHERE ed.active = 1 AND a.active = 1 AND a.recordar_dias > 0
                   AND COALESCE(a.fecha_cierre, '') != ''
             ORDER BY a.fecha_cierre, a.id""").fetchall()
    momento = ahora.strftime("%Y-%m-%dT%H:%M")
    salida = []
    for a in filas:
        vence = vencimiento(a)
        # La que todavía no abrió tampoco se recuerda: un parcial que se rinde hoy de 18 a
        # 20 no tiene, a las 7 de la mañana, nada que se pueda hacer al respecto.
        if not vence or momento > momento_cierre(a) or momento < momento_apertura(a):
            continue
        dia, hora = vence
        salida.append({
            "a": a, "instancia": a["name"], "cursada": f"{a['materia']} {a['periodo']}",
            "dia": dia, "hora": hora, "dias": (dia - ahora.date()).days,
            "sale": dia - timedelta(days=a["recordar_dias"]),
        })
    return salida


def cursantes(db, edition_id: int):
    """A quiénes les corre el plazo: inscriptos y habilitados en esa cursada."""
    return db.execute(
        "SELECT u.* FROM enrollments e JOIN users u ON u.id = e.user_id"
        " WHERE e.edition_id = ? AND e.active = 1 AND u.active = 1 AND u.role = 'student'"
        " ORDER BY u.apellido, u.nombre", (edition_id,)).fetchall()


def que_falta(db, user_id: int, assignment) -> dict | None:
    """En qué estado está la entrega de esta persona. None = ya presentó la definitiva."""
    if final_activa(db, user_id, assignment["id"]):
        return None
    grupo = grupo_de(db, user_id, assignment["id"])
    ids = [m["id"] for m in miembros_de(db, grupo["id"])] if grupo else [user_id]
    reabierta = db.execute(
        f"SELECT 1 FROM submissions WHERE user_id IN ({','.join('?' * len(ids))})"
        " AND assignment_id = ? AND kind = 'final' AND status = 'reabierta' LIMIT 1",
        (*ids, assignment["id"])).fetchone()
    return {"grupo": len(ids) > 1, "reabierta": bool(reabierta),
            "preliminares": practicas_usadas(db, user_id, assignment["id"]),
            "unica": not assignment["max_practicas"]}


def corresponde(db, user, item: dict) -> tuple[dict | None, str]:
    """(qué le falta, motivo). Sin nada que mandarle, lo primero es None y el motivo lo dice."""
    falta = que_falta(db, user["id"], item["a"])
    if not falta:
        return None, "ya entregó"
    previo = db.execute(
        "SELECT enviado_at FROM recordatorios"
        " WHERE user_id = ? AND assignment_id = ? AND cierre = ?",
        (user["id"], item["a"]["id"], item["dia"].isoformat())).fetchone()
    if previo:
        return None, f"ya se le recordó el {fecha_corta(previo['enviado_at'][:10])}"
    if not user["quiere_recordatorios"]:
        return None, "los apagó desde su cuenta"
    if not (user["email"] or "").strip():
        return None, "no tiene correo cargado"
    return falta, "le falta entregar"


def mensaje(user, item: dict, falta: dict) -> tuple:
    """El correo de esta persona, armado con sus datos."""
    dia = item["dia"]
    return emailer.recordatorio_cierre(user["nombre"], {
        "instancia": item["instancia"], "cursada": item["cursada"], "dias": item["dias"],
        "cuando": f"el {SEMANA[dia.weekday()]} {fecha_corta(dia.isoformat())}"
                  f" a las {item['hora']}",
        # A quien nunca eligió una contraseña, un botón a la entrega lo deja en la pantalla
        # de ingreso sin saber cómo seguir. A esa persona se le dice cómo se entra.
        "usuario": "" if (user["clave_fijada_at"] or "").strip() else user["login"],
        **falta,
    }, emailer.url_absoluta(f"/panel/instancia/{item['a']['id']}"),
        emailer.url_absoluta("/cuenta"))


def enviados(db, assignment) -> int:
    """A cuántas personas ya se les recordó el cierre vigente de esta instancia."""
    vence = vencimiento(assignment)
    if not vence:
        return 0
    return db.execute(
        "SELECT COUNT(*) AS n FROM recordatorios WHERE assignment_id = ? AND cierre = ?",
        (assignment["id"], vence[0].isoformat())).fetchone()["n"]


def correr(dry_run: bool = False, forzar: bool = False, solo: str = "",
           ahora: datetime | None = None) -> list[dict]:
    """Manda los recordatorios que correspondan. Devuelve qué pasó con cada persona.

    `forzar` saltea la hora, y nada más que la hora, y solo si además viene `solo`. Es para
    probar: sin ese reparo, forzar el resumen de un docente le escribiría de paso a toda
    una cursada.
    """
    ahora = ahora or datetime.now(AR_TZ)
    en_hora = HORA <= ahora.hour < HORA + VENTANA or bool(forzar and solo)
    with get_db() as db:
        pares = [(item, user) for item in instancias(db, ahora)
                 for user in cursantes(db, item["a"]["edition_id"])
                 if not solo or user["login"] == solo]

    salida = []
    for item, user in pares:
        # Cada persona se mira en el momento, con la base abierta lo justo: en una cursada
        # grande la tanda dura minutos, y en el medio alguien puede estar entregando. El
        # correo se manda con la base ya cerrada, por lo mismo que las invitaciones: es una
        # llamada de red por persona, y tenerla tomada mientras tanto le haría fallar la
        # entrega a quien esté presentando en ese momento.
        with get_db() as db:
            falta, motivo = corresponde(db, user, item)
        fila = {"item": item, "nombre": user["full_name"], "email": user["email"] or "",
                "falta": bool(falta), "enviado": False, "motivo": motivo}
        salida.append(fila)
        if not falta or dry_run:
            continue
        if item["dias"] > item["a"]["recordar_dias"] or not en_hora:
            fila["motivo"] = "todavía no es el momento"
            continue
        ok, fila["motivo"] = emailer.enviar(user["email"], mensaje(user, item, falta))
        fila["enviado"] = ok
        if ok:
            # Solo si salió: con el correo caído se reintenta en la corrida siguiente, en
            # vez de quedar anotado como recordado alguien que no recibió nada.
            with get_db() as db:
                db.execute(
                    "INSERT OR IGNORE INTO recordatorios"
                    " (user_id, assignment_id, cierre, enviado_at) VALUES (?, ?, ?, ?)",
                    (user["id"], item["a"]["id"], item["dia"].isoformat(),
                     ahora.isoformat(timespec="minutes")))
    return salida


def informe(filas: list[dict], ahora: datetime | None = None) -> list[str]:
    """Una línea por instancia: cuándo cierra, cuándo sale el recordatorio y a cuántos."""
    hoy = (ahora or datetime.now(AR_TZ)).date()
    por_instancia = {}
    for f in filas:
        por_instancia.setdefault(f["item"]["a"]["id"], []).append(f)
    lineas = []
    for grupo in por_instancia.values():
        item = grupo[0]["item"]
        sale = item["sale"]
        cuando = (f"sale el {fecha_corta(sale.isoformat())} a las {HORA}" if sale > hoy
                  else f"está en fecha desde el {fecha_corta(sale.isoformat())}")
        resto = {}
        for f in grupo:
            if not f["falta"]:
                resto[f["motivo"]] = resto.get(f["motivo"], 0) + 1
        lineas.append(
            f"{item['instancia']} ({item['cursada']}): cierra el"
            f" {fecha_corta(item['dia'].isoformat())} a las {item['hora']}, {cuando};"
            f" hoy le tocaría a {sum(f['falta'] for f in grupo)} de {len(grupo)}"
            + "".join(f"; {motivo}: {n}" for motivo, n in sorted(resto.items())))
    return lineas

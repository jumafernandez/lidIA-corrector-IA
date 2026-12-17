"""Recordatorio de vencimiento, por correo, a quien todavía no entregó.

El plazo de una entrega se ve al entrar. Pero quien se está por quedar afuera es justamente
quien no entra, y hasta acá se enteraba de que el plazo había vencido después de que venciera.

Cuatro reglas explican casi todo el módulo:

1. **Solo a quien le falta.** Lo que cuenta es la entrega definitiva: quien presentó
   versiones preliminares y no marcó ninguna como definitiva todavía no entregó, y es a
   quien más le sirve enterarse. En un trabajo grupal, la definitiva de cualquiera es la de
   todo el grupo.
2. **Como las notificaciones de un calendario.** Una instancia puede llevar varios, y cada
   uno sale una sola vez, en su día. El que se agrega cuando su día ya pasó no sale. Si el
   equipo docente corre la fecha de cierre, los días son otros y se avisa de nuevo.
3. **A primera hora**, con el día por delante para hacer algo al respecto.
4. **Lo deciden dos personas.** El equipo docente, en cada instancia: si corresponde
   recordarla y qué días. Y cada estudiante, desde su cuenta: si los quiere recibir.
   Viene prendido en los dos lados, porque a quien se le pasa una fecha tampoco se le
   ocurre ir a prender un recordatorio. La excepción son las instancias que ya existían
   cuando esto se instaló: quedan apagadas hasta que el equipo docente las prenda.

Sale con la misma tarea periódica que los avisos al equipo docente: `python -m app.avisos`.
"""
import logging
from datetime import date, datetime, timedelta

from . import emailer
from .db import (AR_TZ, fecha_corta, final_activa, get_config, get_db, grupo_de, miembros_de,
                 momento_apertura, momento_cierre, periodo_sql, practicas_usadas, set_config)

log = logging.getLogger("lidia.recordatorios")

# Lo que trae una instancia nueva: un solo recordatorio, tres días antes.
POR_DEFECTO = "3"

# Salen a las 7, hora de Buenos Aires. La ventana es la misma red que tienen los resúmenes
# del equipo docente: si la corrida de las 7 se pierde o el correo está caído, se reintenta
# en las dos siguientes en vez de esperar al otro día.
HORA, VENTANA = 7, 3

# Con qué nombre se guarda, en la tabla `config`, el último día en que pudo salir la tanda.
ULTIMA = "recordatorios_ultima"

SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def leer(guardado) -> list[int]:
    """Con cuántos días de anticipación avisa una instancia, en el orden en que salen.

    Se guarda «7,3,1»: una semana, tres días y un día antes. Vacío es no avisar.
    """
    partes = str(guardado or "").split(",")
    return sorted({int(p) for p in partes if p.strip().isdecimal()}, reverse=True)


def del_formulario(cuanto: list[str], unidad: list[str]) -> str:
    """Las filas de la ficha («3» y «días», «1» y «semanas»), como se guardan."""
    dias = {int(n) * int(por) for n, por in zip(cuanto, unidad)
            if n.strip().isdecimal() and int(n) <= 365 and por in ("1", "7")}
    return ",".join(str(d) for d in sorted(dias, reverse=True))


def en_palabras(guardado) -> str:
    """Para leer en la ficha: «1 semana, 3 días y 1 día antes»."""
    dias = leer(guardado)
    partes = []
    for d in filter(None, dias):
        n, nombre = (d // 7, "semana") if d % 7 == 0 else (d, "día")
        partes.append(f"{n} {nombre}{'s' if n != 1 else ''}")
    if partes:
        partes[-1] += " antes"
    if 0 in dias:
        partes.append("el mismo día")
    return " y ".join(filter(None, (", ".join(partes[:-1]), *partes[-1:])))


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


def mananas_perdidas(db, hoy: date) -> int:
    """Cuántas mañanas, antes de la de hoy, pasaron sin que la tanda pudiera salir.

    Es la diferencia entre un recordatorio que no salió porque el servidor estaba caído, que
    hay que mandar apenas vuelva, y uno que se agregó cuando su día ya había pasado, que no.
    """
    try:
        ultima = date.fromisoformat(get_config(db).get(ULTIMA, ""))
    except ValueError:
        return 0
    return max(0, (hoy - ultima).days - 1)


def instancias(db, ahora: datetime) -> list[dict]:
    """Las que hoy reciben entregas, tienen fecha de cierre y llevan recordatorio."""
    perdidas = mananas_perdidas(db, ahora.date())
    filas = db.execute(
        f"""SELECT a.*, c.name AS materia, {periodo_sql('ed')} AS periodo
              FROM assignments a
              JOIN course_editions ed ON ed.id = a.edition_id
              JOIN courses c ON c.id = ed.course_id
             WHERE ed.active = 1 AND a.active = 1 AND a.recordar_dias != ''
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
        dias, avisos = (dia - ahora.date()).days, leer(a["recordar_dias"])
        salida.append({
            "a": a, "instancia": a["name"], "cursada": f"{a['materia']} {a['periodo']}",
            "dia": dia, "hora": hora, "dias": dias, "avisos": avisos,
            # El de hoy; si hubo mañanas perdidas, el último que quedó sin salir. Uno solo:
            # después de un corte largo nadie tiene que recibir tres correos juntos.
            "toca": min((d for d in avisos if dias <= d <= dias + perdidas), default=None),
            "sigue": max((d for d in avisos if d < dias), default=None),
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
    if not user["quiere_recordatorios"]:
        return None, "los apagó desde su cuenta"
    if not (user["email"] or "").strip():
        return None, "no tiene correo cargado"
    return falta, "le falta entregar"


def ya_salio(db, user_id: int, item: dict) -> bool:
    """Si a esta persona ya se le mandó el recordatorio que toca hoy."""
    return bool(db.execute(
        "SELECT 1 FROM recordatorios"
        " WHERE user_id = ? AND assignment_id = ? AND cierre = ? AND dias = ?",
        (user_id, item["a"]["id"], item["dia"].isoformat(), item["toca"])).fetchone())


def mensaje(user, item: dict, falta: dict) -> tuple:
    """El correo de esta persona, armado con sus datos."""
    def el_dia(d: date) -> str:
        return f"el {SEMANA[d.weekday()]} {fecha_corta(d.isoformat())}"
    sigue = item["sigue"]
    return emailer.recordatorio_cierre(user["nombre"], {
        "instancia": item["instancia"], "cursada": item["cursada"], "dias": item["dias"],
        "cuando": f"{el_dia(item['dia'])} a las {item['hora']}",
        "sigue": "" if sigue is None else el_dia(item["dia"] - timedelta(days=sigue)),
        # A quien nunca eligió una contraseña, un botón a la entrega lo deja en la pantalla
        # de ingreso sin saber cómo seguir. A esa persona se le dice cómo se entra.
        "usuario": "" if (user["clave_fijada_at"] or "").strip() else user["login"],
        **falta,
    }, emailer.url_absoluta(f"/panel/instancia/{item['a']['id']}"),
        emailer.url_absoluta("/cuenta"))


def enviados(db, assignment) -> int:
    """A cuántas personas ya les llegó algún recordatorio del cierre vigente."""
    vence = vencimiento(assignment)
    if not vence:
        return 0
    return db.execute(
        "SELECT COUNT(DISTINCT user_id) AS n FROM recordatorios"
        " WHERE assignment_id = ? AND cierre = ?",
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

    salida, fallaron = [], 0
    for item, user in pares:
        # Cada persona se mira en el momento, con la base abierta lo justo: en una cursada
        # grande la tanda dura minutos, y en el medio alguien puede estar entregando. El
        # correo se manda con la base ya cerrada, por lo mismo que las invitaciones: es una
        # llamada de red por persona, y tenerla tomada mientras tanto le haría fallar la
        # entrega a quien esté presentando en ese momento.
        with get_db() as db:
            falta, motivo = corresponde(db, user, item)
            previo = ya_salio(db, user["id"], item)
        fila = {"item": item, "nombre": user["full_name"], "email": user["email"] or "",
                "falta": bool(falta), "enviado": False, "motivo": motivo}
        salida.append(fila)
        if not falta or dry_run:
            continue
        if item["toca"] is None or not en_hora or previo:
            fila["motivo"] = ("ya se le mandó" if previo else f"sale a las {HORA}"
                              if item["toca"] is not None else "hoy no le toca ninguno")
            continue
        ok, fila["motivo"] = emailer.enviar(user["email"], mensaje(user, item, falta))
        fila["enviado"] = ok
        if not ok:
            fallaron += 1
            continue
        # Solo si salió: con el correo caído se reintenta en la corrida siguiente, en vez
        # de quedar anotado como recordado alguien que no recibió nada.
        with get_db() as db:
            db.execute(
                "INSERT OR IGNORE INTO recordatorios"
                " (user_id, assignment_id, cierre, dias, enviado_at) VALUES (?, ?, ?, ?, ?)",
                (user["id"], item["a"]["id"], item["dia"].isoformat(), item["toca"],
                 ahora.isoformat(timespec="minutes")))

    # La mañana cuenta como hecha aunque no hubiera nada para mandar, y no cuenta si no pudo
    # salir ninguno: ahí el que está caído es el correo, y mañana hay que ponerse al día.
    if en_hora and not dry_run and not solo:
        if not fallaron or any(f["enviado"] for f in salida):
            with get_db() as db:
                set_config(db, ULTIMA, ahora.date().isoformat())
    return salida


def informe(filas: list[dict], ahora: datetime | None = None) -> list[str]:
    """Una línea por instancia: cuándo cierra, qué días salen los recordatorios y a cuántos."""
    ahora = ahora or datetime.now(AR_TZ)
    hoy = ahora.date()
    manana = hoy + timedelta(days=ahora.hour >= HORA + VENTANA)   # la próxima tanda
    por_instancia = {}
    for f in filas:
        por_instancia.setdefault(f["item"]["a"]["id"], []).append(f)
    lineas = []
    for grupo in por_instancia.values():
        item = grupo[0]["item"]
        salen = {item["dia"] - timedelta(days=d) for d in item["avisos"]}
        salen = {d for d in salen if d >= manana}
        if item["toca"] is not None and item["toca"] > item["dias"]:
            salen.add(manana)   # quedó sin salir y va en la próxima
        cuando = (f"recordatorio el {', el '.join(fecha_corta(d.isoformat()) for d in sorted(salen))}"
                  f" a las {HORA}" if salen else "no queda ningún recordatorio por salir")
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

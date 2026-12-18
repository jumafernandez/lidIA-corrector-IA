"""Aviso por correo del estado de las cursadas, para el equipo docente.

El inicio ya muestra lo que hay para hacer —la cola de devoluciones sin firmar y las
instancias que siguen recibiendo entregas—, pero eso solo lo ve quien entra. Y el momento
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

from . import cierre, emailer, recordatorios
from .db import (AR_TZ, fecha_corta, final_activa, get_db, grupo_de, init_db, miembros_de,
                 periodo_sql)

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

# Cuántas líneas de cada bloque entran en el cuerpo del correo. Pasado eso el correo deja
# de ser un aviso y pasa a ser un listado, que es lo que la aplicación ya hace mejor: lo
# que no entra se cuenta («y 12 más») y se mira entrando.
TOPE = 10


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


def abiertas_de(db, ids, hoy: str):
    """Instancias que todavía reciben entregas y donde falta gente por entregar.

    Una sola regla, a propósito. Cubre lo que está por vencer y también lo que quedó
    abierto después de que la cursada terminó, que es el caso que no avisa nadie: el plazo
    sigue corriendo, el equipo docente ya desconectó, y la entrega llega a una casilla que
    nadie mira. Lo que ya entregó todo el mundo no aparece: no hay nada que hacer ahí.
    """
    filtro, args = _cond("a.edition_id", ids)
    filas = db.execute(
        f"""SELECT a.id, a.name, a.fecha_cierre, a.edition_id, ed.fecha_fin,
                   c.name AS materia, {periodo_sql('ed')} AS periodo
              FROM assignments a
              JOIN course_editions ed ON ed.id = a.edition_id
              JOIN courses c ON c.id = ed.course_id
             WHERE {filtro} AND ed.active = 1 AND a.active = 1 AND a.requiere_revision = 1
                   AND (COALESCE(a.fecha_cierre, '') = '' OR a.fecha_cierre >= ?)
             ORDER BY COALESCE(NULLIF(a.fecha_cierre, ''), '9999'), a.id""",
        (*args, hoy)).fetchall()
    filas = [{**dict(f), **avance(db, f["id"], f["edition_id"])} for f in filas]
    return [f for f in filas if f["entregaron"] < f["inscriptos"]]


def avance(db, assignment_id: int, edition_id: int) -> dict:
    """Cómo viene una entrega, contada por persona: quién presentó la definitiva, quién está
    en camino y quién todavía no empezó. Los tres suman el estudiantado al que le corre el
    plazo.

    Las reglas son las de los recordatorios, para que el inicio, este correo y el que recibe
    el estudiantado no se contradigan: en un trabajo grupal lo que entrega uno vale para todo
    el grupo, y una definitiva reabierta vuelve a estar en camino.
    """
    personas = recordatorios.cursantes(db, edition_id)
    cuenta = {"inscriptos": len(personas), "entregaron": 0, "en_curso": 0, "sin_empezar": 0}
    for u in personas:
        if final_activa(db, u["id"], assignment_id):
            cuenta["entregaron"] += 1
            continue
        grupo = grupo_de(db, u["id"], assignment_id)
        ids = [m["id"] for m in miembros_de(db, grupo["id"])] if grupo else [u["id"]]
        empezo = db.execute(
            f"SELECT 1 FROM submissions WHERE user_id IN ({','.join('?' * len(ids))})"
            " AND assignment_id = ? LIMIT 1", (*ids, assignment_id)).fetchone()
        cuenta["en_curso" if empezo else "sin_empezar"] += 1
    return cuenta


def en_numeros(a: dict) -> list[str]:
    """«2 entregaron», «6 en curso», «21 sin empezar»: lo mismo en el inicio y en el correo."""
    n = a["entregaron"]
    return [f"{n} entregó" if n == 1 else f"{n} entregaron",
            f"{a['en_curso']} en curso", f"{a['sin_empezar']} sin empezar"]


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
    instancia abierta es una novedad aunque todavía no haya nada para firmar.
    """
    if not hay_algo(p):
        return ""
    partes = [f"p{r['id']}" for r in p["pendientes"]]
    partes += [f"a{r['id']}:{r['entregaron']}/{r['inscriptos']}" for r in p["abiertas"]]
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
    """Días que lleva esperando una entrega. Las fechas se guardan en UTC."""
    d = _desde_iso((created_at or "").replace(" ", "T"))
    if not d:
        return 0
    if d.tzinfo is AR_TZ or d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max(0, (ahora - d).days)


def resumen(p: dict, ahora: datetime) -> dict:
    """El correo en forma de tablero: dos números y las alertas que los explican.

    Deliberadamente no lleva la lista de quién entregó qué. El correo avisa que hay algo
    y qué tan apurado es; el detalle se mira entrando, que es donde además se puede hacer
    algo al respecto. Un correo que repite la pantalla entera obliga a leerlo dos veces.
    """
    hoy = ahora.date()
    esperas = sorted((_espera(r["created_at"], ahora) for r in p["pendientes"]), reverse=True)

    abiertas = []
    for r in p["abiertas"]:
        cierre = (r["fecha_cierre"] or "").strip()
        dias = None
        if cierre:
            try:
                dias = (datetime.fromisoformat(cierre[:10]).date() - hoy).days
            except ValueError:
                dias = None
        fin = (r["fecha_fin"] or "").strip()
        abiertas.append({
            "instancia": r["name"], "cursada": f"{r['materia']} {r['periodo']}",
            "cierre": fecha_corta(cierre), "dias": dias,
            "termino": bool(fin and fin[:10] < hoy.isoformat()), "fin": fecha_corta(fin),
            "faltan": r["inscriptos"] - r["entregaron"],
            "entregaron": r["entregaron"], "inscriptos": r["inscriptos"],
            "en_curso": r["en_curso"], "sin_empezar": r["sin_empezar"],
        })

    cerradas = [{"cursada": f"{r['materia']} {r['periodo']}",
                 "cuando": fecha_corta((r["cerrada_at"] or "")[:10])} for r in p["cerradas"]]

    plazos = [a["dias"] for a in abiertas if a["dias"] is not None]
    return {
        "para_firmar": len(p["pendientes"]),
        "espera_max": esperas[0] if esperas else 0,
        "abiertas": len(abiertas),
        "cierra_en": min(plazos) if plazos else None,
        "faltan": sum(a["faltan"] for a in abiertas),
        "en_curso": sum(a["en_curso"] for a in abiertas),
        "cerradas": len(cerradas),
        "alertas": _alertas(abiertas, esperas, cerradas),
    }


# Días a partir de los cuales una firma pendiente deja de ser «lo de ayer». Una semana es
# lo que tarda una devolución en llegar tarde: el trabajo siguiente ya está en curso.
DEMORA = 7
# Plazo que cierra dentro de esta cantidad de días: ahí ya no alcanza con saberlo, hay que
# decidir si se recuerda, si se extiende o si se deja cerrar.
INMINENTE = 7


def _alertas(abiertas: list, esperas: list, cerradas: list) -> list[dict]:
    """Lo que apremia, telegráfico: un título y los datos sueltos al lado.

    Es lo único que el correo argumenta, y lo argumenta sin oraciones: quien lo abre en el
    teléfono tiene que poder decidir si entra o no sin leer un párrafo. Todo lo demás son
    dos números.
    """
    urgentes, avisos = [], []

    viejas = [d for d in esperas if d >= DEMORA]
    if viejas:
        n = len(viejas)
        urgentes.append({
            "nivel": "urgente", "cursada": "",
            "titulo": f"{n} devolución{'es' if n != 1 else ''} sin firmar",
            "datos": [f"hace más de {DEMORA} días", f"la más vieja, {viejas[0]}"],
        })

    for a in abiertas:
        d, cuenta = a["dias"], en_numeros(a)
        if d is not None and d <= INMINENTE:
            urgentes.append({
                "nivel": "urgente", "titulo": a["instancia"], "cursada": a["cursada"],
                "datos": ["cierra hoy" if d == 0
                          else f"cierra en {d} día{'s' if d != 1 else ''}", *cuenta],
            })
        elif a["termino"]:
            avisos.append({
                "nivel": "aviso", "titulo": a["instancia"], "cursada": a["cursada"],
                "datos": [f"cursada terminada el {a['fin']}", *cuenta],
            })
        elif d is None:
            avisos.append({
                "nivel": "aviso", "titulo": a["instancia"], "cursada": a["cursada"],
                "datos": ["sin fecha de cierre", *cuenta],
            })
    for c in cerradas:
        avisos.append({
            "nivel": "aviso", "titulo": c["cursada"], "cursada": "",
            "datos": [f"se cerró sola el {c['cuando']}", "ya no recibe entregas"],
        })
    return (urgentes + avisos)[:TOPE]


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
                  f"{f['pendientes']} para firmar, {f['abiertas']} abiertas - {f['motivo']}")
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m app.avisos",
        description="Manda a cada docente el estado de sus cursadas, según lo que eligió, y"
                    " le recuerda el cierre a quien todavía no entregó.")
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
    for parte in (_docentes, _estudiantes):
        try:
            parte(args)
        except Exception:  # noqa: BLE001
            log.exception("Falló una parte de la corrida de avisos (%s)", parte.__name__)
            fallo = 1
    return fallo


if __name__ == "__main__":
    raise SystemExit(main())

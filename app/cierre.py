"""Cierre automático de cursadas terminadas.

`course_editions.active` dice si una cursada sigue abierta, pero cerrarla era un acto
manual, y nadie entra a cerrar algo que ya no usa. El resultado es que toda pantalla que
liste cursadas crece para siempre: la de 2026 convive con la de 2030 porque ninguna se
dio nunca por terminada.

Una cursada se cierra sola cuando se cumplen las tres:

Actúa una sola vez por cursada: si se cerró sola y alguien la reabrió, no vuelve a
cerrarla. La marca `cerrada_at` queda puesta aunque se reabra, y es lo que lo garantiza.

1. **Venció todo lo que tenía fecha**: el último cierre de sus instancias activas, o el fin
   de la cursada, lo que sea más tarde. Sin ninguna de las dos fechas no se cierra nunca —
   el sistema no tiene con qué decidir y no es cosa de inventarle una.
2. **Pasó el margen**: `MARGEN_DIAS` después de esa fecha. Cerrar al día siguiente del
   vencimiento es cerrarle la puerta a la entrega tardía que se acordó por fuera, y esa
   persona se encuentra con el curso trabado sin que nadie se lo haya dicho.
3. **No quedó nada sin firmar**: si hay una devolución esperando revisión, la cursada sigue
   teniendo trabajo y no está terminada, por más que las fechas digan otra cosa.

Cerrar quita capacidades —la cursada pasa a solo lectura—, así que queda registrado en
`cerrada_at`, se informa en el resumen por correo, y se revierte desde la ficha de la
cursada marcando de nuevo la casilla de activa.
"""
import logging
from datetime import datetime, timedelta

from .db import AR_TZ, periodo_sql

log = logging.getLogger("lidia.cierre")

# Días de gracia después del último vencimiento. Acordado con el equipo docente: una
# semana es lo que tarda en aparecer la entrega tardía que se habló en clase.
MARGEN_DIAS = 7


def candidatas(db, hoy: str):
    """Cursadas en condiciones de cerrarse. `hoy` en ISO, «2026-12-17»."""
    limite = (datetime.fromisoformat(hoy).date() - timedelta(days=MARGEN_DIAS)).isoformat()
    filas = db.execute(
        f"""SELECT ed.id, ed.fecha_fin, c.name AS materia, {periodo_sql('ed')} AS periodo,
                   (SELECT MAX(SUBSTR(a.fecha_cierre, 1, 10)) FROM assignments a
                     WHERE a.edition_id = ed.id AND a.active = 1
                       AND COALESCE(a.fecha_cierre, '') != '') AS ultimo_plazo,
                   (SELECT COUNT(*) FROM submissions s
                      JOIN assignments a ON a.id = s.assignment_id
                     WHERE a.edition_id = ed.id AND s.kind = 'final'
                       AND s.status = 'pendiente') AS sin_firmar
              FROM course_editions ed
              JOIN courses c ON c.id = ed.course_id
             -- Una sola vez por cursada. Si ya se cerró sola y alguien la reabrió, fue una
             -- decisión explícita —casi siempre para recibir una entrega tardía que se
             -- habló por fuera— y un automatismo no está para revertirla a la hora. La
             -- marca queda puesta justamente para eso: no se borra al reabrir.
             WHERE ed.active = 1 AND ed.cerrada_at = ''""").fetchall()

    listas = []
    for f in filas:
        if f["sin_firmar"]:
            continue
        # La más tardía de las dos fechas: cerrar antes de que venza un plazo todavía
        # vigente sería cerrar una cursada que sigue recibiendo entregas.
        ultima = max((f["ultimo_plazo"] or "")[:10], (f["fecha_fin"] or "")[:10])
        if not ultima or ultima >= limite:
            continue
        listas.append({"id": f["id"], "cursada": f"{f['materia']} {f['periodo']}",
                       "ultima": ultima})
    return listas


def cerrar(db, ahora: datetime | None = None) -> list[dict]:
    """Cierra las que correspondan y devuelve cuáles fueron. Sin candidatas no toca nada."""
    ahora = ahora or datetime.now(AR_TZ)
    listas = candidatas(db, ahora.date().isoformat())
    for c in listas:
        db.execute("UPDATE course_editions SET active = 0, cerrada_at = ? WHERE id = ?",
                   (ahora.isoformat(timespec="minutes"), c["id"]))
        log.info("Cursada cerrada automáticamente: %s (último vencimiento %s)",
                 c["cursada"], c["ultima"])
    return listas


def cerradas_desde(db, ids, desde: str):
    """Cursadas de este docente que se cerraron solas después de `desde`.

    Es lo que el resumen por correo tiene para contar: una cursada que se cerró sin que
    nadie lo pidiera es exactamente la clase de cosa que no se puede dejar en silencio.
    """
    cond, args = ("1 = 1", []) if ids is None else (
        (f"ed.id IN ({','.join('?' * len(ids))})", list(ids)) if ids else ("1 = 0", []))
    return db.execute(
        f"""SELECT ed.id, ed.cerrada_at, c.name AS materia, {periodo_sql('ed')} AS periodo
              FROM course_editions ed
              JOIN courses c ON c.id = ed.course_id
             WHERE {cond} AND ed.cerrada_at != '' AND ed.cerrada_at > ?
             ORDER BY ed.cerrada_at DESC""", (*args, desde)).fetchall()

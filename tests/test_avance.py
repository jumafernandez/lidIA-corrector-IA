"""Cómo viene una entrega: los mismos números en la pantalla de entregas, el inicio y el correo."""
import pathlib
import re
import sys
from datetime import datetime

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


@pytest.fixture()
def cursada(tmp_path, monkeypatch):
    """Una instancia con gente en cada situación. Cuentan 9: 5 con la definitiva, 1 con una
    preliminar, 1 que la tiene que volver a presentar y 2 que no entregaron nada."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BASE_PATH", raising=False)
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from app import db
    db.init_db()

    def sql(consulta, *args):
        with db.get_db() as con:
            return con.execute(consulta, args).lastrowid

    def persona(login, role="student", inscripta=1, habilitada=1):
        uid = sql("INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
                  " VALUES (?, '!', ?, ?, ?, '')", login, login.title(), role, habilitada)
        sql("INSERT INTO enrollments (edition_id, user_id, active, created_at) VALUES (1, ?, ?, '')",
            uid, inscripta)
        return uid

    def entrega(uid, kind, status):
        sql("INSERT INTO submissions (user_id, assignment_id, kind, status, created_at)"
            " VALUES (?, 1, ?, ?, '2026-12-01 00:00:00')", uid, kind, status)

    sql("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
    sql("INSERT INTO course_editions (id, course_id, anio, etiqueta, active, fecha_inicio, created_at)"
        " VALUES (1, 1, 2026, '2026', 1, '2000-01-01', '')")
    sql("INSERT INTO assignments (id, edition_id, name, active, requiere_revision, fecha_cierre,"
        " created_at) VALUES (1, 1, 'Propuesta', 1, 1, '2099-12-28T23:59', '')")

    entrega(persona("definitiva"), "final", "pendiente")
    entrega(persona("aprobada"), "final", "aprobada")
    entrega(persona("preliminar"), "practica", "ok")
    las_dos = persona("preliminar-y-definitiva")            # cuenta una sola vez, en la definitiva
    entrega(las_dos, "practica", "ok")
    entrega(las_dos, "final", "aprobada")
    entrega(persona("reabierta"), "final", "reabierta")     # tiene que volver a presentarla
    persona("nada")
    persona("otra")
    # En un grupo, la definitiva de una vale para las dos.
    una, otra = persona("grupo-una"), persona("grupo-otra")
    g = sql("INSERT INTO grupos (assignment_id, created_at) VALUES (1, '')")
    for uid in (una, otra):
        sql("INSERT INTO grupo_miembros (grupo_id, user_id, assignment_id) VALUES (?, ?, 1)", g, uid)
    entrega(una, "final", "pendiente")
    # No cuentan: no les corre el plazo.
    entrega(persona("dada-de-baja", inscripta=0), "practica", "ok")
    persona("deshabilitada", habilitada=0)
    persona("docente", role="docente")
    return db


NUMEROS = [(1, "solo con preliminar"), (5, "con definitiva"), (2, "sin entregar"),
           (1, "con reentrega pendiente")]


@pytest.fixture()
def coordinacion(cursada):
    from fastapi.testclient import TestClient
    from app import auth
    from app.main import app
    with cursada.get_db() as con:
        uid = con.execute("INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
                          " VALUES ('coordinacion', '!', 'Coordinación', 'admin', 1, '')").lastrowid
    return TestClient(app, cookies={auth.COOKIE_NAME: auth.create_session(uid)})


def _sql(db, consulta, *args):
    with db.get_db() as con:
        con.execute(consulta, args)


def _tarjetas(cliente, donde=""):
    """Lo que se lee en las tarjetas de la pantalla de entregas, y de qué instancias son."""
    pagina = cliente.get(f"/admin/entregas{donde}").text
    limpio = lambda h: " ".join(re.sub(r"<[^>]+>", " ", h).split())
    return ([limpio(m) for m in re.findall(r'<div class="stat ?[^"]*">(.*?)</div>', pagina, re.S)],
            [limpio(m) for m in re.findall(r'<h2 class="de-quien">(.*?)</h2>', pagina, re.S)], pagina)


def test_cada_persona_cae_en_un_solo_lugar(cursada):
    from app import avisos
    with cursada.get_db() as con:
        a = cursada.get_assignment(con, 1)
        cuenta = avisos.avance(con, a)
    assert cuenta == {"total": 9, "definitiva": 5, "preliminar": 1, "reentrega": 1, "nada": 2,
                      "por_revisar": 2}
    numeros = avisos.en_numeros({**dict(a), **cuenta})
    assert numeros == NUMEROS and sum(n for n, _ in numeros) == cuenta["total"]


def test_lo_que_no_puede_haber_no_se_nombra():
    from app.avisos import en_numeros
    examen = {"max_practicas": 0, "preliminar": 0, "definitiva": 4, "nada": 2, "reentrega": 0}
    assert en_numeros(examen) == [(4, "con definitiva"), (2, "sin entregar")]


def test_las_tarjetas_de_la_pantalla_de_entregas(coordinacion):
    tarjetas, titulos, pagina = _tarjetas(coordinacion)
    assert tarjetas == [*(f"{n} de 9 {rotulo}" for n, rotulo in NUMEROS), "2 definitivas por revisar"]
    assert titulos == ["Propuesta cierra el 28/12/2099 23:59"]
    assert '<div class="stat stat-warn">' in pagina         # lo que hay para revisar, en rojo
    assert _tarjetas(coordinacion, "?instancia=1")[:2] == (tarjetas, [])


def test_con_una_cursada_van_todas_sus_instancias_y_con_varias_las_que_piden_algo(cursada, coordinacion):
    """La que cerró y está corregida se ve en su cursada, pero no entre las de todas."""
    _sql(cursada, "INSERT INTO assignments (id, edition_id, name, active, fecha_cierre, created_at)"
                  " VALUES (2, 1, 'Vieja', 1, '2020-05-01', '')")
    _sql(cursada, "INSERT INTO assignments (id, edition_id, name, active, fecha_cierre, created_at)"
                  " VALUES (3, 1, 'Borrador', 0, '2099-05-01', '')")
    _sql(cursada, "INSERT INTO course_editions (id, course_id, anio, etiqueta, active, fecha_inicio, created_at)"
                  " VALUES (2, 1, 2099, '2099', 1, '2099-03-01', '')")
    _sql(cursada, "INSERT INTO assignments (id, edition_id, name, active, fecha_cierre, created_at)"
                  " VALUES (4, 2, 'Todavía no empezó', 1, '2099-07-01', '')")
    assert _tarjetas(coordinacion, "?curso=1")[1] == [
        "Vieja cerró el 1/5/2020", "Propuesta cierra el 28/12/2099 23:59"]
    assert _tarjetas(coordinacion)[1] == ["Propuesta Taller 2026 - cierra el 28/12/2099 23:59"]
    assert _tarjetas(coordinacion, "?curso=2")[0] == []
    # Con algo por revisar, la que cerró vuelve a pedir atención.
    _sql(cursada, "INSERT INTO submissions (user_id, assignment_id, kind, status, created_at)"
                  " SELECT id, 2, 'final', 'pendiente', '' FROM users WHERE login = 'nada'")
    assert len(_tarjetas(coordinacion)[1]) == 2


def test_con_muchas_instancias_abiertas_se_cuentan_las_que_no_entran(cursada, coordinacion):
    _sql(cursada, "INSERT INTO course_editions (id, course_id, anio, etiqueta, active, created_at)"
                  " VALUES (2, 1, 2025, '2025', 1, '')")
    for i in range(2, 9):
        _sql(cursada, "INSERT INTO assignments (id, edition_id, name, active, created_at)"
                      " VALUES (?, 2, ?, 1, '')", i, f"TP {i}")
    _t, titulos, pagina = _tarjetas(coordinacion)
    assert len(titulos) == 5 and "Hay 3 instancias más con entregas" in pagina
    _t, titulos, pagina = _tarjetas(coordinacion, "?curso=2")
    assert len(titulos) == 7 and "más con entregas" not in pagina


def test_el_inicio_dice_los_mismos_numeros(coordinacion):
    assert " - ".join(f"{n} {rotulo}" for n, rotulo in NUMEROS) in coordinacion.get("/").text


# ------------------------------------------- el correo al equipo docente

def _correo(db, cuando=datetime(2099, 12, 25, 21, 0), **cambios):
    from app import avisos, emailer
    ahora = cuando.replace(tzinfo=db.AR_TZ)
    with db.get_db() as con:
        p = {"pendientes": avisos.pendientes_de(con, None), "cerradas": [],
             "abiertas": avisos.abiertas_de(con, None, ahora.date().isoformat()), **cambios}
    return emailer.aviso_estado("Ana", avisos.resumen(p, ahora), "https://ejemplo.test")


def test_el_correo_lleva_los_numeros_de_las_tarjetas(cursada):
    _sql(cursada, "UPDATE submissions SET created_at = '2099-12-23 15:00:00'")
    asunto, texto, html = _correo(cursada)
    assert asunto == "2 definitivas por revisar - «Propuesta» cierra en 3 días"
    assert "2 definitivas por revisar (la más vieja, hace 2 días)" in texto
    assert "Propuesta - cierra en 3 días" in texto
    assert " - ".join(f"{n} {rotulo}" for n, rotulo in NUMEROS) + " (de 9)" in texto
    limpio = " ".join(re.sub(r"<[^>]+>", " ", html).split())
    for n, rotulo in NUMEROS:
        assert f"{n} de 9 {rotulo}" in limpio
    assert "#e8590c" in html                                # lo que hay para revisar, en rojo


CERRADA = {"id": 1, "materia": "Taller", "periodo": "2026", "cerrada_at": "2099-12-24T00:05"}


@pytest.mark.parametrize("cuando, cambios, asunto", [
    # Sin nada para revisar, cuántas personas ya cumplieron.
    (datetime(2099, 12, 28, 21), {"pendientes": []}, "«Propuesta» cierra hoy - 5 de 9 con definitiva"),
    (datetime(2099, 12, 27, 21), {"pendientes": []}, "«Propuesta» cierra mañana - 5 de 9 con definitiva"),
    (datetime(2099, 11, 1, 21), {"pendientes": []}, "«Propuesta» - 5 de 9 con definitiva"),
    (datetime(2099, 11, 1, 21), {}, "2 definitivas por revisar"),
    (datetime(2099, 11, 1, 21), {"pendientes": [], "abiertas": [], "cerradas": [CERRADA]}, "1 cursada cerrada"),
])
def test_el_asunto_dice_lo_que_importa_ese_dia(cursada, cuando, cambios, asunto):
    assert _correo(cursada, cuando, **cambios)[0] == asunto


def test_el_asunto_con_varias_entregas_abiertas(cursada):
    for i in range(2, 8):
        _sql(cursada, "INSERT INTO assignments (id, edition_id, name, active, fecha_cierre, created_at)"
                      " VALUES (?, 1, ?, 1, '2099-12-28', '')", i, f"TP {i}")
    asunto, texto, _html = _correo(cursada, pendientes=[])
    assert asunto == "7 entregas por cerrar" and "Y 2 entregas abiertas más." in texto
    assert _correo(cursada, datetime(2099, 11, 1, 21), pendientes=[])[0] == "7 entregas abiertas"


def test_un_examen_que_cerro_a_la_tarde_no_cierra_hoy(cursada):
    """El correo sale a la noche. Los números siguen: es cuando más interesan."""
    _sql(cursada, "UPDATE assignments SET fecha_cierre = '2099-12-25T20:00'")
    asunto, texto, _html = _correo(cursada, pendientes=[])
    assert asunto == "«Propuesta» - 5 de 9 con definitiva"
    assert "Propuesta - cerró hoy" in texto and "cierra" not in texto
    assert "cierra hoy" in _correo(cursada, datetime(2099, 12, 25, 19, 59), pendientes=[])[0]


def test_la_de_anoche_no_es_de_hoy(cursada):
    from app import avisos
    ahora = datetime(2099, 12, 25, 20, 5, tzinfo=cursada.AR_TZ)
    assert avisos._espera("2099-12-25 23:00:00", ahora) == 0       # hoy a las 20
    assert avisos._espera("2099-12-25 01:30:00", ahora) == 1       # anoche a las 22:30


def test_sin_nada_que_contar_no_se_arma(cursada):
    with pytest.raises(ValueError):
        _correo(cursada, pendientes=[], abiertas=[])

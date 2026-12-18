"""Cómo viene una entrega: entregaron, en curso y sin empezar, en el inicio y en el correo."""
import pathlib
import sys
from datetime import datetime

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


@pytest.fixture()
def cursada(tmp_path, monkeypatch):
    """Una instancia con gente en cada situación. Cuentan 8: 4 entregaron, 2 en curso, 2 sin empezar."""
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


def test_cada_persona_cae_en_un_solo_lugar(cursada):
    from app import avisos
    with cursada.get_db() as con:
        cuenta = avisos.avance(con, 1, 1)
    assert cuenta == {"inscriptos": 8, "entregaron": 4, "en_curso": 2, "sin_empezar": 2}


def test_en_numeros():
    from app.avisos import en_numeros
    assert en_numeros({"entregaron": 4, "en_curso": 2, "sin_empezar": 2}) == [
        "4 entregaron", "2 en curso", "2 sin empezar"]
    assert en_numeros({"entregaron": 1, "en_curso": 0, "sin_empezar": 0})[0] == "1 entregó"


def test_el_correo_dice_los_tres_numeros(cursada):
    from app import avisos, emailer
    ahora = datetime(2099, 12, 25, 21, 0, tzinfo=cursada.AR_TZ)
    with cursada.get_db() as con:
        p = {"pendientes": [], "cerradas": [],
             "abiertas": avisos.abiertas_de(con, None, ahora.date().isoformat())}
    r = avisos.resumen(p, ahora)
    assert r["alertas"][0]["datos"] == ["cierra en 3 días", "4 entregaron", "2 en curso",
                                        "2 sin empezar"]
    _, texto, html = emailer.aviso_estado("Ana", r, "https://ejemplo.test")
    assert "faltan 4 entregas, 2 en curso" in texto
    assert "Propuesta - cierra en 3 días - 4 entregaron - 2 en curso - 2 sin empezar" in texto
    assert "2 sin empezar" in html


def test_el_inicio_dice_los_tres_numeros(cursada):
    from fastapi.testclient import TestClient
    from app import auth
    from app.main import app
    with cursada.get_db() as con:
        uid = con.execute("INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
                          " VALUES ('coordinacion', '!', 'Coordinación', 'admin', 1, '')").lastrowid
    cliente = TestClient(app, cookies={auth.COOKIE_NAME: auth.create_session(uid)})
    assert "4 entregaron - 2 en curso - 2 sin empezar" in cliente.get("/").text

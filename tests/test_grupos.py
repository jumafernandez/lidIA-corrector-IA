"""Grupos de TP: un DNI por campo, sumar a alguien más, y qué se dice de cada documento."""
import pathlib
import sys
from urllib.parse import parse_qs, urlparse

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

# Gente inventada. Carla estudia en otra cursada; Dani y Eli ya armaron su grupo.
GENTE = {"yo": "30111222", "ana": "30222333", "beto": "30333444", "fede": "30777888",
         "carla": "30444555", "dani": "30555666", "eli": "30666777"}


@pytest.fixture()
def lidia(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BASE_PATH", raising=False)
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from app import auth, db, main
    db.init_db()
    ids = {}
    with db.get_db() as con:
        con.execute("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
        for eid in (1, 2):
            con.execute("INSERT INTO course_editions (id, course_id, anio, etiqueta, created_at)"
                        " VALUES (?, 1, 2026, ?, '')", (eid, f"C{eid}"))
        con.execute("INSERT INTO assignments (id, edition_id, name, active, max_integrantes, created_at)"
                    " VALUES (1, 1, 'Trabajo final', 1, 3, '')")
        for quien, dni in GENTE.items():
            ids[quien] = con.execute(
                "INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
                " VALUES (?, '!', ?, 'student', 1, '')", (dni, quien.title() + " Prueba")).lastrowid
            con.execute("INSERT INTO enrollments (edition_id, user_id, active, created_at)"
                        " VALUES (?, ?, 1, '')", (2 if quien == "carla" else 1, ids[quien]))
        g = con.execute("INSERT INTO grupos (assignment_id, created_at) VALUES (1, '')").lastrowid
        for quien in ("dani", "eli"):
            con.execute("INSERT INTO grupo_miembros (grupo_id, user_id, assignment_id)"
                        " VALUES (?, ?, 1)", (g, ids[quien]))
    cliente = TestClient(app=main.app, cookies={auth.COOKIE_NAME: auth.create_session(ids["yo"])},
                         follow_redirects=False)
    return cliente, db, ids


def _dni(cliente, dni):
    return cliente.get("/panel/instancia/1/grupo/dni", params={"dni": dni}).json()


def _armar(cliente, *campos):
    r = cliente.post("/panel/instancia/1/grupo", data={"companero": list(campos)})
    assert r.status_code == 303, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    return q.get("msg", [""])[0], q.get("err", [""])[0]


def _grupo(db, uid):
    with db.get_db() as con:
        g = db.grupo_de(con, uid, 1)
        return sorted(m["full_name"] for m in db.miembros_de(con, g["id"])) if g else []


def test_un_dni_de_la_cursada_dice_de_quien_es(lidia):
    cliente, _db, ids = lidia
    assert _dni(cliente, "30.222.333") == {"ok": True, "id": ids["ana"], "nombre": "Ana Prueba",
                                           "inicial": "A", "foto": False}


def test_un_dni_ajeno_no_dice_de_quien_es(lidia):
    """El de otra cursada y el que no existe reciben la misma respuesta, sin nombre."""
    cliente, *_ = lidia
    otra, nadie = _dni(cliente, GENTE["carla"]), _dni(cliente, "99999999")
    assert otra["ok"] is False and "Carla" not in otra["motivo"]
    assert otra["motivo"].replace(GENTE["carla"], "X") == nadie["motivo"].replace("99999999", "X")


def test_el_propio_y_el_de_otro_grupo(lidia):
    cliente, *_ = lidia
    assert _dni(cliente, GENTE["yo"])["motivo"] == "Ese es tu propio documento."
    assert _dni(cliente, GENTE["dani"])["motivo"] == "Dani Prueba ya está en otro grupo."


def test_se_arma_con_un_campo_por_integrante(lidia):
    cliente, db, ids = lidia
    msg, err = _armar(cliente, GENTE["ana"], GENTE["beto"])
    assert err == "" and msg.startswith("Grupo armado con Ana Prueba y Beto Prueba.")
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Beto Prueba", "Yo Prueba"]


def test_el_campo_vacio_no_cuenta_y_las_comas_siguen_andando(lidia):
    cliente, db, ids = lidia
    _armar(cliente, f"{GENTE['ana']}, {GENTE['beto']}", "")
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Beto Prueba", "Yo Prueba"]


def test_no_se_pasa_del_tope(lidia):
    cliente, db, ids = lidia
    _msg, err = _armar(cliente, GENTE["ana"], GENTE["beto"], GENTE["fede"])
    assert err == "El máximo es de 3 integrantes por grupo."
    assert _grupo(db, ids["yo"]) == []


def test_un_error_no_arma_nada_y_dice_cual(lidia):
    cliente, db, ids = lidia
    _msg, err = _armar(cliente, GENTE["ana"], GENTE["carla"])
    assert err == f"No hay nadie con el DNI {GENTE['carla']} en esta cursada."
    assert _grupo(db, ids["yo"]) == []


def test_se_suma_a_alguien_al_grupo_ya_armado(lidia):
    cliente, db, ids = lidia
    _armar(cliente, GENTE["ana"])
    msg, err = _armar(cliente, GENTE["beto"])
    assert (msg, err) == ("Sumaste a Beto Prueba al grupo.", "")
    assert _grupo(db, ids["ana"]) == ["Ana Prueba", "Beto Prueba", "Yo Prueba"]
    _msg, err = _armar(cliente, GENTE["fede"])
    assert err == "El máximo es de 3 integrantes por grupo."


def test_cargar_a_quien_ya_esta_no_suma_nada(lidia):
    cliente, db, ids = lidia
    _armar(cliente, GENTE["ana"])
    _msg, err = _armar(cliente, GENTE["ana"])
    assert err == "Esas personas ya están en tu grupo."
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Yo Prueba"]


def test_con_entregas_el_grupo_queda_cerrado(lidia):
    cliente, db, ids = lidia
    _armar(cliente, GENTE["ana"])
    with db.get_db() as con:
        con.execute("INSERT INTO submissions (user_id, assignment_id, kind, status, created_at)"
                    " VALUES (?, 1, 'practica', 'ok', '')", (ids["ana"],))
    _msg, err = _armar(cliente, GENTE["beto"])
    assert err.startswith("El grupo ya tiene entregas")
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Yo Prueba"]


def test_la_pantalla_tiene_un_campo_por_lugar_libre(lidia):
    cliente, *_ = lidia
    r = cliente.get("/panel/instancia/1")
    assert r.status_code == 200, r.text[:300]
    assert r.text.count('name="companero"') == 2 and "Tercer integrante" in r.text
    _armar(cliente, GENTE["ana"])
    r = cliente.get("/panel/instancia/1")
    assert r.text.count('name="companero"') == 1 and "Sumar a alguien más" in r.text
    assert "Ana Prueba" in r.text and "2 de 3 integrantes" in r.text

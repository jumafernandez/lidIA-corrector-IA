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
    def como(quien):
        return TestClient(app=main.app, cookies={auth.COOKIE_NAME: auth.create_session(ids[quien])},
                          follow_redirects=False)
    return como("yo"), db, ids, como


def _dni(cliente, dni):
    return cliente.get("/panel/instancia/1/grupo/dni", params={"dni": dni}).json()


def _destino(r):
    assert r.status_code == 303, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    return q.get("msg", [""])[0], q.get("err", [""])[0]


def _armar(cliente, *campos):
    return _destino(cliente.post("/panel/instancia/1/grupo", data={"companero": list(campos)}))


def _salir(cliente):
    return _destino(cliente.post("/panel/instancia/1/grupo", data={"action": "salir"}))


def _entrega(db, uid, kind="practica", status="ok"):
    """Una versión ya corregida, anotada con el grupo que tenía su autor al subirla."""
    with db.get_db() as con:
        g = db.grupo_de(con, uid, 1)
        return con.execute(
            "INSERT INTO submissions (user_id, assignment_id, kind, status, ai_feedback_md, grupo_id,"
            " created_at) VALUES (?, 1, ?, ?, 'Bien encaminado.', ?, '')",
            (uid, kind, status, g["id"] if g else None)).lastrowid


def _grupo(db, uid):
    with db.get_db() as con:
        g = db.grupo_de(con, uid, 1)
        return sorted(m["full_name"] for m in db.miembros_de(con, g["id"])) if g else []


def test_un_dni_de_la_cursada_dice_de_quien_es(lidia):
    cliente, _db, ids, _como = lidia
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
    cliente, db, ids, _como = lidia
    msg, err = _armar(cliente, GENTE["ana"], GENTE["beto"])
    assert err == "" and msg.startswith("Grupo armado con Ana Prueba y Beto Prueba.")
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Beto Prueba", "Yo Prueba"]


def test_el_campo_vacio_no_cuenta_y_las_comas_siguen_andando(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, f"{GENTE['ana']}, {GENTE['beto']}", "")
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Beto Prueba", "Yo Prueba"]


def test_no_se_pasa_del_tope(lidia):
    cliente, db, ids, _como = lidia
    _msg, err = _armar(cliente, GENTE["ana"], GENTE["beto"], GENTE["fede"])
    assert err == "El máximo es de 3 integrantes por grupo."
    assert _grupo(db, ids["yo"]) == []


def test_un_error_no_arma_nada_y_dice_cual(lidia):
    cliente, db, ids, _como = lidia
    _msg, err = _armar(cliente, GENTE["ana"], GENTE["carla"])
    assert err == f"No hay nadie con el DNI {GENTE['carla']} en esta cursada."
    assert _grupo(db, ids["yo"]) == []


def test_se_suma_a_alguien_al_grupo_ya_armado(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    msg, err = _armar(cliente, GENTE["beto"])
    assert (msg, err) == ("Sumaste a Beto Prueba al grupo.", "")
    assert _grupo(db, ids["ana"]) == ["Ana Prueba", "Beto Prueba", "Yo Prueba"]
    _msg, err = _armar(cliente, GENTE["fede"])
    assert err == "El máximo es de 3 integrantes por grupo."


def test_cargar_a_quien_ya_esta_no_suma_nada(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    _msg, err = _armar(cliente, GENTE["ana"])
    assert err == "Esas personas ya están en tu grupo."
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Yo Prueba"]


def test_con_entregas_ya_no_se_suma_a_nadie(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    _entrega(db, ids["ana"])
    _msg, err = _armar(cliente, GENTE["beto"])
    assert err == "El grupo ya tiene entregas: ya no se puede sumar a nadie."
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


def test_cualquiera_del_grupo_presenta_la_definitiva(lidia):
    """La versión la subió Ana; la presenta como definitiva su compañera."""
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    sid = _entrega(db, ids["ana"])
    r = cliente.post(f"/entrega/{sid}/final")
    assert r.status_code == 303 and r.headers["location"].split("?")[0] != "/panel", r.headers["location"]
    with db.get_db() as con:
        final = db.final_activa(con, ids["yo"], 1)
        assert final is not None and final["promovida_de"] == sid
        assert db.final_activa(con, ids["ana"], 1)["id"] == final["id"]


def test_quien_no_es_del_grupo_no_presenta_la_definitiva(lidia):
    cliente, db, ids, como = lidia
    _armar(cliente, GENTE["ana"])
    sid = _entrega(db, ids["ana"])
    r = como("fede").post(f"/entrega/{sid}/final")
    assert r.headers["location"] == "/panel"
    with db.get_db() as con:
        assert db.final_activa(con, ids["ana"], 1) is None


def test_la_ultima_version_del_grupo_se_ofrece_a_todos(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    _entrega(db, ids["ana"])
    r = cliente.get("/panel/instancia/1")
    assert "Marcar esa versión como definitiva" in r.text
    assert "la entrega definitiva de todo el grupo" in r.text


def test_se_sale_con_entregas_y_cada_uno_se_lleva_lo_suyo(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"], GENTE["beto"])
    _entrega(db, ids["yo"])
    _entrega(db, ids["ana"])
    msg, err = _salir(cliente)
    assert err == "" and "Te llevaste las versiones que subiste vos" in msg
    assert _grupo(db, ids["yo"]) == []
    assert _grupo(db, ids["ana"]) == ["Ana Prueba", "Beto Prueba"]
    with db.get_db() as con:
        assert db.practicas_usadas(con, ids["yo"], 1) == 1
        assert db.practicas_usadas(con, ids["beto"], 1) == 1


def test_el_ultimo_en_irse_no_rompe_nada(lidia):
    """Las entregas siguen nombrando al grupo: queda vacío, pero no se puede borrar."""
    cliente, db, ids, como = lidia
    _armar(cliente, GENTE["ana"])
    _entrega(db, ids["ana"])
    _salir(cliente)
    msg, err = _salir(como("ana"))
    assert err == "" and msg.startswith("Saliste del grupo")
    assert _grupo(db, ids["ana"]) == []


def test_con_la_definitiva_presentada_no_se_sale(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    _entrega(db, ids["ana"], kind="final", status="pendiente")
    _msg, err = _salir(cliente)
    assert err.startswith("El grupo ya presentó la entrega definitiva")
    assert _grupo(db, ids["yo"]) == ["Ana Prueba", "Yo Prueba"]


def test_la_pantalla_ofrece_salir_salvo_con_la_definitiva(lidia):
    cliente, db, ids, _como = lidia
    _armar(cliente, GENTE["ana"])
    _entrega(db, ids["ana"])
    r = cliente.get("/panel/instancia/1")
    assert "Salir del grupo" in r.text and "Sumar a alguien más" not in r.text
    assert "Te llevás las versiones que subiste vos" in r.text
    _entrega(db, ids["ana"], kind="final", status="pendiente")
    r = cliente.get("/panel/instancia/1")
    assert "Salir del grupo" not in r.text and "no cambia más" in r.text

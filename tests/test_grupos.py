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


# ------------------------------------------------- lo que ve el equipo docente

def _docente(db):
    """Alguien de coordinación: ve todas las cursadas."""
    from fastapi.testclient import TestClient
    from app import auth, main
    with db.get_db() as con:
        uid = con.execute("INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
                          " VALUES ('docente', '!', 'Docente Prueba', 'admin', 1, '')").lastrowid
    return TestClient(app=main.app, cookies={auth.COOKIE_NAME: auth.create_session(uid)},
                      follow_redirects=False)


GRUPAL = 'pill-mini">Grupal</span>'
INDIVIDUAL = 'pill-mini">Individual</span>'


def test_el_docente_ve_con_quien_es_la_entrega_grupal(lidia):
    _cliente, db, ids, _como = lidia
    practica = _entrega(db, ids["dani"])
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    docente = _docente(db)
    lista = docente.get("/admin/entregas").text
    assert GRUPAL in lista and "con Eli Prueba" in lista
    revision = docente.get(f"/admin/final/{final}").text
    assert GRUPAL in revision and "vale también para Eli Prueba" in revision
    assert f"{GRUPAL} con Eli Prueba" in docente.get(f"/entrega/{practica}").text


def test_la_entrega_de_quien_va_solo_dice_individual(lidia):
    _cliente, db, ids, _como = lidia
    _entrega(db, ids["ana"])
    lista = _docente(db).get("/admin/entregas").text
    assert INDIVIDUAL in lista and GRUPAL not in lista


def test_sin_grupos_en_la_instancia_no_se_marca_nada(lidia):
    """Si la instancia es individual para todos, la marca no dice nada nuevo: no se pone."""
    _cliente, db, ids, _como = lidia
    with db.get_db() as con:
        con.execute("UPDATE assignments SET max_integrantes = 1 WHERE id = 1")
        con.execute("DELETE FROM grupo_miembros")
        con.execute("DELETE FROM grupos")
    sid = _entrega(db, ids["ana"])
    docente = _docente(db)
    for pagina in (docente.get("/admin/entregas").text, docente.get(f"/entrega/{sid}").text):
        assert INDIVIDUAL not in pagina and GRUPAL not in pagina


def test_quien_se_fue_del_grupo_ya_no_figura_en_la_entrega(lidia):
    """Cuenta el grupo de hoy: si Eli se va, lo que subió Dani queda como de Dani solo."""
    _cliente, db, ids, como = lidia
    _entrega(db, ids["dani"])
    _salir(como("eli"))
    lista = _docente(db).get("/admin/entregas").text
    assert INDIVIDUAL in lista and "Eli Prueba" not in lista


# ------------------------------------------- a quién le llega lo que firma el docente

@pytest.fixture()
def correo(lidia, monkeypatch):
    """Un correo de mentira: anota lo que habría salido, y a quién. Sin campus vinculado."""
    from app import emailer, lti
    monkeypatch.setattr(lti, "habilitado", lambda: False)
    salieron = {}

    def enviar(para, mensaje):
        if not para:
            return False, "No se envió ningún correo: no hay dirección cargada."
        assert para not in salieron, f"dos correos a {para}"
        salieron[para] = mensaje
        return True, f"Se envió un correo a {para}."
    monkeypatch.setattr(emailer, "enviar", enviar)
    _cliente, db, ids, _como = lidia
    with db.get_db() as con:
        for quien, uid in ids.items():
            con.execute("UPDATE users SET email = ? WHERE id = ?", (f"{quien}@ejemplo.test", uid))
    return salieron


@pytest.fixture()
def campus(lidia, correo, monkeypatch):
    """Un campus de mentira con la instancia vinculada: el libro de notas es un diccionario."""
    from app import lti, lti_servicios, lti_storage
    _cliente, db, ids, _como = lidia
    lti_storage.init_lti_db()
    libro = {}
    monkeypatch.setattr(lti, "habilitado", lambda: True)
    monkeypatch.setattr(lti_servicios, "enviar_nota",
                        lambda iss, url, sub, nota, *resto: libro.update({sub: nota}))
    monkeypatch.setattr(lti_servicios, "quedo_registrada",
                        lambda iss, url, sub: (sub in libro, libro.get(sub)))
    monkeypatch.setattr(lti_servicios, "resultados",
                        lambda iss, url: {sub: {"nota": nota} for sub, nota in libro.items()})
    with db.get_db() as con:
        con.execute("INSERT INTO lti_servicios (iss, client_id, deployment_id, context_id,"
                    " assignment_id, lineitem_url, visto_at) VALUES ('c', '1', '1', 'x', 1, 'https://c/li', '')")

    def entro(*quienes):
        with db.get_db() as con:
            for quien in quienes:
                con.execute("INSERT INTO lti_identidades (iss, client_id, deployment_id, sub, user_id,"
                            " created_at, visto_at) VALUES ('c', '1', '1', ?, ?, '', '')",
                            (f"sub-{quien}", ids[quien]))
    return libro, entro


def _firmar(docente, sid, **datos):
    """Lo que hace el botón de la pantalla de revisión. Devuelve los avisos que ve el docente."""
    r = docente.post(f"/admin/final/{sid}", data=datos)
    assert r.status_code == 303, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    return q.get("msg", [""])[0], q.get("correo", [""])[0]


def test_la_devolucion_del_grupo_les_llega_a_todos(lidia, correo):
    _cliente, db, ids, _como = lidia
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    msg, aviso = _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.", nota="9")
    assert sorted(correo) == ["dani@ejemplo.test", "eli@ejemplo.test"]
    for quien in ("dani", "eli"):
        _asunto, texto, html = correo[f"{quien}@ejemplo.test"]
        for cuerpo in (texto, html):
            assert f"Hola {quien.title()}:" in cuerpo and "la entrega de tu grupo" in cuerpo
            assert "Muy bien." in cuerpo and "Nota: 9" in cuerpo
    assert msg == "Devolución publicada para el grupo de Dani Prueba."
    assert aviso == "Se envió un correo a dani@ejemplo.test y eli@ejemplo.test."


def test_la_devolucion_individual_le_llega_a_una_sola_persona(lidia, correo):
    _cliente, db, ids, _como = lidia
    final = _entrega(db, ids["ana"], kind="final", status="pendiente")
    msg, aviso = _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.", nota="9")
    assert list(correo) == ["ana@ejemplo.test"]
    texto = correo["ana@ejemplo.test"][1]
    assert "la devolución de tu entrega de «Trabajo final»." in texto and "grupo" not in texto
    assert msg == "Devolución publicada para Ana Prueba."
    assert aviso == "Se envió un correo a ana@ejemplo.test."


def test_reabrir_les_avisa_a_todos_con_el_motivo(lidia, correo):
    _cliente, db, ids, _como = lidia
    final = _entrega(db, ids["eli"], kind="final", status="pendiente")
    msg, _aviso = _firmar(_docente(db), final, action="reabrir", motivo="Falta el código.")
    assert sorted(correo) == ["dani@ejemplo.test", "eli@ejemplo.test"]
    for asunto, texto, _html in correo.values():
        assert "Reabrimos la entrega de tu grupo" in asunto
        assert "Pueden corregirla" in texto and "Falta el código." in texto
    assert msg == "Entrega del grupo de Eli Prueba reabierta: pueden volver a entregar."


def test_si_a_uno_le_falta_la_direccion_los_demas_reciben_igual(lidia, correo):
    _cliente, db, ids, _como = lidia
    with db.get_db() as con:
        con.execute("UPDATE users SET email = '' WHERE id = ?", (ids["dani"],))
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    _msg, aviso = _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.")
    assert list(correo) == ["eli@ejemplo.test"]
    assert aviso == ("Se envió un correo a eli@ejemplo.test. "
                     "Sin correo para Dani Prueba: no hay dirección cargada.")


def test_si_falla_para_todos_se_dice_una_sola_vez(lidia, correo):
    _cliente, db, ids, _como = lidia
    with db.get_db() as con:
        con.execute("UPDATE users SET email = ''")
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    _msg, aviso = _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.")
    assert aviso == "No se envió ningún correo: no hay dirección cargada."


def test_quien_se_fue_del_grupo_no_recibe_la_devolucion(lidia, correo):
    _cliente, db, ids, como = lidia
    _entrega(db, ids["dani"])
    _salir(como("eli"))
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.")
    assert list(correo) == ["dani@ejemplo.test"]


def test_las_pantallas_dicen_a_que_direcciones_llega(lidia, correo):
    """El docente ve las de todo el grupo; cada estudiante, sólo la propia."""
    _cliente, db, ids, como = lidia
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    assert "se notifica a dani@ejemplo.test y eli@ejemplo.test" in _docente(db).get(f"/admin/final/{final}").text
    de_eli = como("eli").get(f"/entrega/{final}").text
    assert "te va a llegar a eli@ejemplo.test" in de_eli and "dani@ejemplo.test" not in de_eli


def test_la_nota_va_al_campus_para_cada_integrante(lidia, correo, campus):
    _cliente, db, ids, _como = lidia
    libro, entro = campus
    entro("dani", "eli")
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    msg, _aviso = _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.", nota="9")
    assert libro == {"sub-dani": 9.0, "sub-eli": 9.0}
    assert msg.endswith(" Y quedó registrada en el campus para Dani Prueba y Eli Prueba (9 de 10).")
    from app import lti
    _servicio, filas, _err = lti._comparar_notas(1)
    assert {f["nombre"]: f["estado"] for f in filas} == {"Dani Prueba": "igual", "Eli Prueba": "igual"}


def test_se_dice_quien_del_grupo_nunca_entro_desde_el_campus(lidia, correo, campus):
    """Y cuando entra, su nota aparece para mandar en la pantalla que compara."""
    _cliente, db, ids, _como = lidia
    libro, entro = campus
    entro("dani")
    final = _entrega(db, ids["dani"], kind="final", status="pendiente")
    docente = _docente(db)
    msg, _aviso = _firmar(docente, final, action="aprobar", feedback="Muy bien.", nota="9")
    assert libro == {"sub-dani": 9.0}
    assert " Y quedó registrada en el campus para Dani Prueba (9 de 10)." in msg
    assert "(al campus no se mandó para Eli Prueba: esta persona nunca entró desde ahí)" in msg
    entro("eli")
    docente.post("/lti/notas/1", data={"user_id": str(ids["eli"])})
    assert libro == {"sub-dani": 9.0, "sub-eli": 9.0}


def test_la_nota_individual_al_campus_se_cuenta_como_siempre(lidia, correo, campus):
    _cliente, db, ids, _como = lidia
    libro, entro = campus
    entro("ana")
    final = _entrega(db, ids["ana"], kind="final", status="pendiente")
    msg, _aviso = _firmar(_docente(db), final, action="aprobar", feedback="Muy bien.", nota="9")
    assert libro == {"sub-ana": 9.0}
    assert msg == "Devolución publicada para Ana Prueba. Y quedó registrada en el campus (9 de 10)."

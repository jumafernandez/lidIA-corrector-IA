"""El trabajo final contra la propuesta que se le aprobó a cada persona: de dónde sale, cuál se
usa cuando hay varias, y qué pasa cuando no hay ninguna."""
import pathlib
import re
import sys
from urllib.parse import parse_qs, urlparse

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

PROPUESTA, FINAL, EXAMEN, AJENA = 1, 2, 3, 4      # las instancias; la última es de otra cursada
TEXTO = "El trabajo compara dos modelos sobre reclamos de una distribuidora. " * 4


def propone(quien):
    return f"{quien.title()} propone clasificar reclamos con BERT y evaluarlo con F1 macro. " * 3


def _entro(db, ids, quien, status="aprobada", nota=8, aid=PROPUESTA, grupo=None):
    """La definitiva de una propuesta, con lo que le contestó el equipo docente."""
    with db.get_db() as con:
        return con.execute(
            "INSERT INTO submissions (user_id, assignment_id, kind, status, original_filename, work_text,"
            " ai_feedback_md, final_feedback_md, nota, grupo_id, created_at)"
            " VALUES (?, ?, 'final', ?, ?, ?, 'De la IA.', ?, ?, ?, '')",
            (ids[quien], aid, status, f"{quien}.pdf", propone(quien),
             f"A {quien.title()} le conviene sumar una línea de base.", nota, grupo)).lastrowid


def _grupo(db, ids, aid, *quienes):
    with db.get_db() as con:
        g = con.execute("INSERT INTO grupos (assignment_id, created_at) VALUES (?, '')", (aid,)).lastrowid
        for q in quienes:
            con.execute("INSERT INTO grupo_miembros (grupo_id, user_id, assignment_id) VALUES (?, ?, ?)",
                        (g, ids[q], aid))
    return g


@pytest.fixture()
def lidia(tmp_path, monkeypatch):
    """Una cursada con su propuesta y su trabajo final vinculados, y gente inventada."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BASE_PATH", raising=False)
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from app import auth, db, lti_storage, main
    db.init_db()
    lti_storage.init_lti_db()
    ids = {}
    with db.get_db() as con:
        con.execute("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
        for eid in (1, 2):
            con.execute("INSERT INTO course_editions (id, course_id, anio, etiqueta, created_at)"
                        " VALUES (?, 1, 2026, ?, '')", (eid, f"C{eid}"))
        for aid, eid, nombre, tipo in ((PROPUESTA, 1, "Propuesta", "abierto"), (FINAL, 1, "Trabajo final", "abierto"),
                                       (EXAMEN, 1, "Parcial", "escrito"), (AJENA, 2, "Otra propuesta", "abierto")):
            con.execute("INSERT INTO assignments (id, edition_id, name, tipo, active, consigna, rubrica,"
                        " max_integrantes, max_practicas, max_preguntas, nota_aprobacion, created_at)"
                        " VALUES (?, ?, ?, ?, 1, 'Hacelo.', '1. Datos.', 3, 3, 3, 7, '')", (aid, eid, nombre, tipo))
        con.execute("UPDATE assignments SET pide_propuesta = 1, propuesta_de = ? WHERE id = ?", (PROPUESTA, FINAL))
        for quien in ("ana", "beto", "caro", "dani"):
            ids[quien] = con.execute(
                "INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
                " VALUES (?, '!', ?, 'student', 1, '')", (quien, quien.title() + " Prueba")).lastrowid
            con.execute("INSERT INTO enrollments (edition_id, user_id, active, created_at) VALUES (1, ?, 1, '')",
                        (ids[quien],))
        ids["docente"] = con.execute(
            "INSERT INTO users (login, password_hash, full_name, role, active, created_at)"
            " VALUES ('docente', '!', 'Docente Prueba', 'admin', 1, '')").lastrowid

    def como(quien):
        return TestClient(app=main.app, cookies={auth.COOKIE_NAME: auth.create_session(ids[quien])},
                          follow_redirects=False)
    return db, ids, como


@pytest.fixture()
def recibe(lidia, monkeypatch):
    """Lo que le llega al modelo en cada entrega. Corrige alguien de mentira: no se llama a ninguno."""
    from app import main
    visto = {}

    def corregir(cfg, nombre, perfil, trabajo, *_):
        visto.update(cfg=dict(cfg), trabajo=trabajo)
        return "Bien encaminado.", "de mentira", {}

    def integridad(material):
        visto["revisado"] = material
        return ""
    monkeypatch.setattr(main, "generate_feedback", corregir)
    monkeypatch.setattr(main, "revisar_integridad", integridad)
    return visto


def _destino(r):
    assert r.status_code == 303, r.text
    u = urlparse(r.headers["location"])
    q = parse_qs(u.query)
    assert "err" not in q, q["err"]
    return u.path, q.get("msg", [""])[0]


def _entregar(db, cliente, adjunta="", **extra):
    archivos = {"propuesta": ("mia.txt", adjunta.encode(), "text/plain")} if adjunta else None
    destino, _ = _destino(cliente.post(
        "/entregar", data={"kind": "practica", "assignment_id": FINAL, "texto": TEXTO, **extra}, files=archivos))
    return _fila(db, int(destino.rsplit("/", 1)[1]))


def _fila(db, sid):
    with db.get_db() as con:
        return con.execute("SELECT * FROM submissions WHERE id = ?", (sid,)).fetchone()


def _pantalla(cliente, ruta):
    """El texto de una página, sin marcas y con los espacios emprolijados."""
    r = cliente.get(ruta)
    assert r.status_code == 200, r.text
    html = re.sub(r"<(script|style).*?</\1>", " ", r.text, flags=re.S)
    texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    return re.sub(r" (?=[.,:)])|(?<=\() ", "", texto), r.text


PANEL = f"/panel/instancia/{FINAL}"


# --------------------------------------------------------------- cuál se usa

def test_toma_la_definitiva_calificada_sin_que_la_suban(lidia, recibe):
    db, ids, como = lidia
    suya = _entro(db, ids, "ana")
    _entro(db, ids, "beto")
    texto, html = _pantalla(como("ana"), PANEL)
    assert "Se corrige contra tu propuesta aprobada (ana.pdf): Lidia ya la tiene" in texto
    assert f'href="/entrega/{suya}"' in html
    assert 'name="propuesta"' not in html and "avisar-si-falta=" not in html

    sub = _entregar(db, como("ana"))
    assert recibe["cfg"]["propuesta"] == propone("ana")
    assert recibe["cfg"]["propuesta_devolucion"] == "A Ana le conviene sumar una línea de base."
    assert (sub["propuesta_sid"], sub["propuesta_text"], sub["sin_propuesta"]) == (suya, propone("ana"), 0)
    # Lo que ya validó el equipo docente no se vuelve a revisar: le quitaría lugar al trabajo.
    assert "propone clasificar" not in recibe["revisado"]


def test_la_propuesta_en_grupo_vale_para_quien_no_la_subio(lidia, recibe):
    """La subió Ana por las dos; en el trabajo final Beto va solo y sigue siendo la suya."""
    db, ids, como = lidia
    suya = _entro(db, ids, "ana", grupo=_grupo(db, ids, PROPUESTA, "ana", "beto"))
    assert "contra tu propuesta aprobada" in _pantalla(como("beto"), PANEL)[0]
    assert _entregar(db, como("beto"))["propuesta_sid"] == suya


def test_la_que_hicieron_juntas_aparece_una_sola_vez(lidia, recibe):
    """El mismo grupo en las dos instancias, que es lo más común: no hay nada que elegir."""
    db, ids, como = lidia
    suya = _entro(db, ids, "ana", grupo=_grupo(db, ids, PROPUESTA, "ana", "beto"))
    _grupo(db, ids, FINAL, "beto", "ana")
    for quien in ("ana", "beto"):
        texto, html = _pantalla(como(quien), PANEL)
        assert "contra tu propuesta aprobada" in texto and 'name="propuesta_id"' not in html
    assert _entregar(db, como("beto"))["propuesta_sid"] == suya


def test_la_aprobada_le_gana_a_la_que_se_adjunte(lidia, recibe):
    """Con la pantalla abierta desde antes de la aprobación, el archivo llega igual."""
    db, ids, como = lidia
    suya = _entro(db, ids, "ana")
    sub = _entregar(db, como("ana"), adjunta="Otra propuesta, distinta de la que se aprobó. " * 5)
    assert recibe["cfg"]["propuesta"] == propone("ana")
    assert (sub["propuesta_sid"], sub["propuesta_text"], sub["sin_propuesta"]) == (suya, propone("ana"), 0)


def test_vale_la_de_alguien_del_grupo_del_trabajo(lidia, recibe):
    """Caro no propuso nada y se suma al grupo de Ana: se dice de quién es, sin abrirle la entrega."""
    db, ids, como = lidia
    de_ana = _entro(db, ids, "ana")
    _grupo(db, ids, FINAL, "ana", "caro")
    texto, html = _pantalla(como("caro"), PANEL)
    assert "contra la propuesta aprobada de Ana Prueba (ana.pdf): Lidia ya la tiene" in texto
    assert f'href="/entrega/{de_ana}"' not in html
    assert como("caro").get(f"/entrega/{de_ana}").status_code == 303
    sub = _entregar(db, como("caro"))
    assert sub["propuesta_sid"] == de_ana
    texto, html = _pantalla(como("caro"), f"/entrega/{sub['id']}")
    assert "Se corrige contra la propuesta aprobada en Propuesta." in texto
    assert f'href="/entrega/{de_ana}"' not in html


def test_con_propuestas_distintas_en_el_grupo_se_elige(lidia, recibe):
    db, ids, como = lidia
    de_beto, de_ana, de_dani = (_entro(db, ids, q) for q in ("beto", "ana", "dani"))
    _grupo(db, ids, FINAL, "ana", "beto")
    html = _pantalla(como("ana"), PANEL)[1]
    elegir = re.search(r'<select name="propuesta_id">(.*?)</select>', html, re.S).group(1)
    assert re.findall(r'<option value="(\d+)">([^<]+)</option>', elegir) == [
        (str(de_ana), "La tuya (ana.pdf)"), (str(de_beto), "La de Beto Prueba (beto.pdf)")]
    assert 'name="propuesta"' not in html

    ana = como("ana")
    assert _entregar(db, ana, propuesta_id=de_beto)["propuesta_sid"] == de_beto
    # Sin elegir, o eligiendo la de alguien de afuera, queda la propia.
    assert _entregar(db, ana)["propuesta_sid"] == de_ana
    assert _entregar(db, ana, propuesta_id=de_dani)["propuesta_sid"] == de_ana


def test_validada_sin_nota_cuenta_como_aprobada(lidia, recibe):
    db, ids, como = lidia
    suya = _entro(db, ids, "ana", nota=None)
    assert _entregar(db, como("ana"))["propuesta_sid"] == suya


# --------------------------------------------------------------- cuando no hay ninguna

@pytest.mark.parametrize("estado, nota, dice", [
    ("pendiente", None, "Tu propuesta está en revisión: cuando el equipo docente la apruebe, Lidia la toma sola"),
    ("aprobada", 6.9, "Todavía no tenés una propuesta aprobada en «Propuesta»"),
    ("reabierta", 8, "Todavía no tenés una propuesta aprobada en «Propuesta»"),
    (None, None, "Todavía no tenés una propuesta aprobada en «Propuesta»"),
])
def test_lo_que_no_esta_aprobado_no_se_usa(lidia, recibe, estado, nota, dice):
    db, ids, como = lidia
    if estado:
        _entro(db, ids, "caro", status=estado, nota=nota)
    texto, html = _pantalla(como("caro"), PANEL)
    assert dice in texto and ("que ya te aprobó" in texto) == (estado != "pendiente")
    assert 'name="propuesta"' in html and 'data-avisar-si-falta="propuesta"' in html

    sub = _entregar(db, como("caro"))
    assert not recibe["cfg"]["propuesta"] and not recibe["cfg"]["propuesta_devolucion"]
    assert (sub["propuesta_sid"], sub["propuesta_text"], sub["sin_propuesta"]) == (None, "", 1)
    assert "se corrigió sin una propuesta aprobada" in _pantalla(como("caro"), f"/entrega/{sub['id']}")[0]


def test_una_aprobada_sin_texto_no_alcanza(lidia, recibe):
    """Si no quedó nada para leer se pide el archivo, en lugar de corregir contra el vacío."""
    db, ids, como = lidia
    vacia = _entro(db, ids, "ana")
    with db.get_db() as con:
        con.execute("UPDATE submissions SET work_text = ' ' WHERE id = ?", (vacia,))
    assert 'name="propuesta"' in _pantalla(como("ana"), PANEL)[1]
    assert _entregar(db, como("ana"))["sin_propuesta"] == 1


def test_un_trabajo_largo_se_lee_entero(lidia, recibe):
    """Lo comprometido suele estar al final: con el texto cortado, figura como que falta."""
    db, ids, como = lidia
    largo = "Marco teórico y antecedentes. " * 5000 + "El código está publicado."     # unas 50 páginas
    destino, _ = _destino(como("ana").post("/entregar", data={"kind": "practica", "assignment_id": FINAL},
                                           files={"archivo": ("final.txt", largo.encode(), "text/plain")}))
    sub = _fila(db, int(destino.rsplit("/", 1)[1]))
    assert recibe["trabajo"] == largo
    assert (sub["work_text"], sub["truncated"]) == (largo, 0)


def test_la_que_se_adjunta_a_mano_queda_marcada(lidia, recibe):
    db, ids, como = lidia
    mia = "Lo que acordamos por correo con el equipo docente. " * 5
    sub = _entregar(db, como("caro"), adjunta=mia)
    assert recibe["cfg"]["propuesta"].strip() == mia.strip() and not recibe["cfg"]["propuesta_devolucion"]
    assert (sub["propuesta_sid"], sub["sin_propuesta"]) == (None, 0)
    # Esta no la vio nadie: entra a la revisión de integridad junto con el trabajo.
    assert "acordamos por correo" in recibe["revisado"]

    _destino(como("caro").post(f"/entrega/{sub['id']}/final"))
    with db.get_db() as con:
        final = db.final_activa(con, ids["caro"], FINAL)["id"]
    texto = _pantalla(como("docente"), f"/admin/final/{final}")[0]
    assert "La propuesta la adjuntó al entregar: no salió de las que calificaron en «Propuesta»" in texto
    assert "Propuesta aprobada que adjuntó" in texto


def test_sin_vincular_la_sigue_adjuntando(lidia, recibe):
    """Como venía siendo: aunque tenga una aprobada, si nadie dijo de dónde sale no se adivina."""
    db, ids, como = lidia
    _entro(db, ids, "ana")
    with db.get_db() as con:
        con.execute("UPDATE assignments SET propuesta_de = NULL")
    texto, html = _pantalla(como("ana"), PANEL)
    assert 'name="propuesta"' in html and "Todavía no tenés" not in texto
    sub = _entregar(db, como("ana"), adjunta="Mi propuesta aprobada, tal cual. " * 6)
    assert sub["propuesta_sid"] is None and "tal cual" in sub["propuesta_text"]
    _destino(como("ana").post(f"/entrega/{sub['id']}/final"))
    assert "no salió de las que calificaron" not in _pantalla(como("docente"), f"/admin/final/{sub['id'] + 1}")[0]


# --------------------------------------------------------------- lo que queda registrado

def test_la_definitiva_conserva_de_donde_salio(lidia, recibe):
    db, ids, como = lidia
    suya = _entro(db, ids, "ana")
    preliminar = _entregar(db, como("ana"))
    _destino(como("ana").post(f"/entrega/{preliminar['id']}/final"))
    with db.get_db() as con:
        final = db.final_activa(con, ids["ana"], FINAL)
    assert (final["propuesta_sid"], final["propuesta_text"]) == (suya, propone("ana"))
    texto, html = _pantalla(como("docente"), f"/admin/final/{final['id']}")
    assert "Propuesta calificada en «Propuesta»" in texto and "la adjuntó al entregar" not in texto
    assert f'href="/entrega/{suya}"' in html


def test_la_que_carga_el_equipo_docente_en_papel(lidia, recibe):
    db, ids, como = lidia
    suya = _entro(db, ids, "ana")
    with db.get_db() as con:
        con.execute("UPDATE assignments SET modalidad = 'ambos' WHERE id = ?", (FINAL,))
    for quien, esperado in (("ana", (suya, 0)), ("caro", (None, 1))):
        ruta, _ = _destino(como("docente").post(f"/admin/instancias/{FINAL}/papel/registrar",
                                                data={"alumno_id": ids[quien], "texto": TEXTO}))
        sub = _fila(db, int(ruta.rsplit("/", 1)[1]))
        assert (sub["propuesta_sid"], sub["sin_propuesta"]) == esperado


def test_las_preguntas_se_contestan_con_la_propuesta_a_la_vista(lidia, recibe, monkeypatch):
    from app import main
    db, ids, como = lidia
    _entro(db, ids, "ana")
    sub = _entregar(db, como("ana"))
    monkeypatch.setattr(main, "answer_question", lambda cfg, *_: recibe.update(pregunta=cfg) or "Por esto.")
    _destino(como("ana").post(f"/entrega/{sub['id']}/pregunta", data={"question": "¿Qué me faltó cumplir?"}))
    assert recibe["pregunta"]["propuesta"] == propone("ana")


# --------------------------------------------------------------- dónde se configura

def _vinculo(db, aid):
    with db.get_db() as con:
        return tuple(con.execute("SELECT pide_propuesta, propuesta_de FROM assignments WHERE id = ?", (aid,)).fetchone())


DATOS = {"name": "Trabajo final", "tipo": "abierto", "requiere_revision": "1", "modalidad": "digital"}


@pytest.mark.parametrize("elige, queda", [
    ({"pide_propuesta": "1", "propuesta_de": PROPUESTA}, (1, PROPUESTA)),
    ({"pide_propuesta": "1", "propuesta_de": ""}, (1, None)),
    ({"pide_propuesta": "1", "propuesta_de": FINAL}, (1, None)),     # ella misma
    ({"pide_propuesta": "1", "propuesta_de": EXAMEN}, (1, None)),    # un examen
    ({"pide_propuesta": "1", "propuesta_de": AJENA}, (1, None)),     # de otra cursada
    ({"propuesta_de": PROPUESTA}, (0, None)),                        # con la casilla sin marcar
])
def test_se_guarda_solo_un_origen_que_sirva(lidia, elige, queda):
    db, ids, como = lidia
    # Está activa: el navegador muestra el tipo deshabilitado y no lo manda.
    datos = {k: v for k, v in DATOS.items() if k != "tipo"}
    _destino(como("docente").post(f"/admin/instancias/{FINAL}/editar", data={**datos, **elige}))
    assert _vinculo(db, FINAL) == queda


def test_se_puede_elegir_al_crear(lidia):
    """Desde la cursada y desde el listado general, que pregunta de qué cursada es."""
    db, ids, como = lidia
    docente = como("docente")
    nueva = {**DATOS, "pide_propuesta": "1", "propuesta_de": PROPUESTA}
    ruta, _ = _destino(docente.post("/admin/cursos/1/instancias", data={**nueva, "name": "Otro final"}))
    assert _vinculo(db, int(ruta.rsplit("/", 1)[1])) == (1, PROPUESTA)
    ruta, _ = _destino(docente.post("/admin/instancias/crear", data={**nueva, "name": "Y otro", "curso_id": 1}))
    assert _vinculo(db, int(ruta.rsplit("/", 1)[1])) == (1, PROPUESTA)
    ruta, _ = _destino(docente.post("/admin/instancias/crear", data={**nueva, "name": "De la otra", "curso_id": 2}))
    assert _vinculo(db, int(ruta.rsplit("/", 1)[1])) == (1, None)


def _opciones(cliente, ruta):
    html = cliente.get(ruta).text
    lista = re.search(r'<select name="propuesta_de">(.*?)</select>', html, re.S).group(1)
    return [(v, bool(elegida), t) for v, elegida, t in
            re.findall(r'<option value="(\d*)"[^>]*?(selected)?>([^<]+)</option>', lista)]


def test_las_opciones_son_los_otros_trabajos_de_la_cursada(lidia):
    db, ids, como = lidia
    docente = como("docente")
    a_mano = "La adjunta cada estudiante al entregar"
    vinculada = ("1", True, "La definitiva calificada en «Propuesta»")
    assert _opciones(docente, f"/admin/instancias/{FINAL}/editar") == [vinculada, ("", False, a_mano)]
    # Al crear viene elegida si hay una sola de la que tomarla; con dos, no se adivina.
    assert _opciones(docente, "/admin/cursos/1/instancias/nueva") == [
        ("1", False, vinculada[2]), ("2", False, "La definitiva calificada en «Trabajo final»"), ("", True, a_mano)]
    assert _opciones(docente, "/admin/cursos/2/instancias/nueva")[0] == (
        "4", True, "La definitiva calificada en «Otra propuesta»")
    # Lo guardado manda, aunque lo guardado sea que la adjunten.
    with db.get_db() as con:
        con.execute("UPDATE assignments SET propuesta_de = NULL")
    assert _opciones(docente, f"/admin/instancias/{FINAL}/editar") == [("1", False, vinculada[2]), ("", True, a_mano)]


def test_la_ficha_dice_contra_que_se_corrige(lidia):
    db, ids, como = lidia
    texto, html = _pantalla(como("docente"), f"/admin/instancias/{FINAL}")
    assert "Se corrige contra la propuesta calificada en Propuesta: nadie la vuelve a subir (cambiar)." in texto
    assert f'href="/admin/instancias/{PROPUESTA}"' in html
    assert "Se corrige contra" not in _pantalla(como("docente"), f"/admin/instancias/{PROPUESTA}")[0]
    with db.get_db() as con:
        con.execute("UPDATE assignments SET propuesta_de = NULL")
    assert ("Se corrige contra la propuesta que adjunta cada estudiante al entregar (cambiar)."
            in _pantalla(como("docente"), f"/admin/instancias/{FINAL}")[0])


def test_borrar_la_propuesta_deja_el_trabajo_como_estaba(lidia):
    db, ids, como = lidia
    _destino(como("docente").post(f"/admin/instancias/{PROPUESTA}", data={"action": "eliminar"}))
    assert _vinculo(db, FINAL) == (1, None)


@pytest.mark.parametrize("copia, vinculada, avisa", [
    ([PROPUESTA, FINAL], True, False), ([FINAL], False, True), ([PROPUESTA], None, False)])
def test_al_duplicar_apunta_a_la_copia(lidia, copia, vinculada, avisa):
    db, ids, como = lidia
    ruta, msg = _destino(como("docente").post("/admin/cursos/1/duplicar", data={
        "anio": "2027", "etiqueta": "2027", "instancias": [str(i) for i in copia]}))
    with db.get_db() as con:
        nuevas = {r["name"]: r for r in con.execute(
            "SELECT * FROM assignments WHERE edition_id = ?", (int(ruta.rsplit("/", 1)[1]),))}
    if FINAL in copia:
        assert nuevas["Trabajo final"]["pide_propuesta"] == 1
        assert nuevas["Trabajo final"]["propuesta_de"] == (nuevas["Propuesta"]["id"] if vinculada else None)
    assert ("En «Trabajo final» la propuesta la va a adjuntar cada estudiante" in msg) == avisa


# --------------------------------------------------------------- lo que se le pide al modelo

CFG = {"curso": "Taller", "instancia": "Trabajo final", "consigna": "Hacelo.", "rubrica": "1. Datos.",
       "tipo": "abierto", "marca": "abc123", "pide_propuesta": True}


def test_el_apartado_se_pide_solo_si_hay_propuesta(lidia):
    from app import llm
    con = llm._system_prompt({**CFG, "propuesta": propone("ana")}, "", "practica")
    sin = llm._system_prompt(CFG, "", "practica")
    assert "exactamente estos seis" in con and "### Cumplimiento de la propuesta" in con
    assert con.index("### Evaluación por criterio") < con.index("### Cumplimiento") < con.index("### Fortalezas")
    assert "Lo propuesto es el piso" in con and "no cambia el nivel de ningún criterio" in con
    assert "exactamente estos cinco" in sin and "Cumplimiento de la propuesta" not in sin
    assert "no hay ninguna disponible" in sin
    # Quien no pide propuesta no se entera de nada de esto.
    assert "propuesta" not in llm._system_prompt({**CFG, "pide_propuesta": False}, "", "practica").lower()


def test_va_entera_y_la_devolucion_docente_queda_afuera_del_material(lidia):
    """La propuesta la escribió el estudiante y va entre marcas; lo que le contestaron, no."""
    from app import llm
    larga = "Relevamiento. " * 1500 + "Compromiso final: publicar el código."
    cfg = {**CFG, "propuesta": larga, "propuesta_devolucion": "Sumá una línea de base."}
    pedido = llm._user_prompt(cfg, "Ana", TEXTO, False)
    entre_marcas = re.search(r"<<<PROPUESTA abc123>>>(.*?)<<<FIN PROPUESTA abc123>>>", pedido, re.S).group(1)
    assert "Compromiso final: publicar el código." in entre_marcas
    assert "Sumá una línea de base." in pedido and "Sumá una línea de base." not in entre_marcas
    assert "Un cambio que responde a algo que ahí se le sugirió está bien" in (
        llm._system_prompt(cfg, "", "practica"))
    assert "se le sugirió" not in llm._system_prompt({**cfg, "propuesta_devolucion": ""}, "", "practica")


def test_la_pregunta_lleva_el_trabajo_entero_y_la_propuesta(lidia, monkeypatch):
    from app import llm
    largo = TEXTO * 200 + "El código está publicado."
    pedidos = []
    monkeypatch.setattr(llm, "model_info", lambda *_: {"configured": True, "model": "de mentira"})
    monkeypatch.setattr(llm, "_pedir", lambda mensajes, **_: pedidos.append(mensajes[1]["content"]) or ("Por esto.", "", {}))
    for cfg in ({**CFG, "propuesta": propone("ana")}, CFG):
        assert llm.answer_question(cfg, "Ana", largo, "Falta el código.", [], "¿Qué me faltó?") == "Por esto."
    con, sin = pedidos
    assert largo in con and largo in sin
    assert propone("ana").strip() in re.search(r"<<<PROPUESTA (\w+)>>>(.*?)<<<FIN PROPUESTA \1>>>", con, re.S).group(2)
    assert "PROPUESTA" not in sin

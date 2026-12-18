"""Duplicar una cursada: el programa y cada instancia, con su material y todos sus ajustes."""
import pathlib
import sys
from urllib.parse import parse_qs, unquote, urlparse

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

# Una instancia de cada clase, con los ajustes lejos de sus valores por defecto: si la copia
# perdiera alguno, volvería al defecto y la comparación lo mostraría.
INSTANCIAS = [
    {"id": 1, "name": "Propuesta", "tipo": "abierto", "consigna": "Proponé un caso.",
     "rubrica": "Pertinencia.\nDatos.", "prompt_extra": "Es una propuesta.", "max_practicas": 3,
     "max_preguntas": 3, "max_integrantes": 2, "requiere_revision": 1, "pide_propuesta": 0,
     "pide_repo": 0, "usa_vision": 0, "en_plataforma": 0, "modalidad": "digital",
     "nota_aprobacion": 7, "recordar_dias": "3,0"},
    {"id": 2, "name": "Trabajo final", "tipo": "abierto", "consigna": "Implementalo.",
     "rubrica": "Calidad.\nMétricas.", "prompt_extra": "", "max_practicas": 2,
     "max_preguntas": 5, "max_integrantes": 3, "requiere_revision": 1, "pide_propuesta": 1,
     "pide_repo": 1, "usa_vision": 1, "en_plataforma": 0, "modalidad": "digital",
     "nota_aprobacion": 8, "recordar_dias": "7"},
    {"id": 3, "name": "Parcial en papel", "tipo": "escrito", "consigna": "Resolvé.",
     "respuestas": "1: 4", "max_practicas": 0, "max_preguntas": 0, "max_integrantes": 1,
     "requiere_revision": 0, "modalidad": "papel", "nota_aprobacion": 6, "recordar_dias": ""},
    {"id": 4, "name": "Examen en la plataforma", "tipo": "choice", "consigna": "Elegí.",
     "max_practicas": 0, "max_preguntas": 0, "requiere_revision": 1, "en_plataforma": 1,
     "modalidad": "digital", "nota_aprobacion": 6, "recordar_dias": "1"},
    {"id": 5, "name": "Borrador sin rúbrica", "tipo": "abierto", "consigna": "Todavía no.",
     "active": 0, "max_integrantes": 2, "nota_aprobacion": 7},
]


@pytest.fixture()
def lidia(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BASE_PATH", raising=False)
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from app import auth, db, main
    db.init_db()
    with db.get_db() as con:
        con.execute("INSERT INTO users (id, login, password_hash, full_name, role, active, created_at)"
                    " VALUES (1, 'coordinacion', '!', 'Coordinación', 'admin', 1, '')")
        con.execute("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
        con.execute("INSERT INTO course_editions (id, course_id, anio, etiqueta, created_at,"
                    " fecha_inicio, fecha_fin, programa, programa_archivo) VALUES (1, 1, 2026,"
                    " '2026', '', '2026-11-17', '2026-12-15', 'Unidad 1. Redes.', 'programa.docx')")
        for a in INSTANCIAS:
            fila = {"edition_id": 1, "active": 1, "fecha_apertura": "2026-11-17T00:00",
                    "fecha_cierre": "2026-12-10T21:00", "created_at": "", **a}
            con.execute(f"INSERT INTO assignments ({', '.join(fila)})"
                        f" VALUES ({', '.join('?' * len(fila))})", list(fila.values()))
        for aid in (3, 4):
            con.execute("INSERT INTO assignment_items (assignment_id, orden, enunciado, respuesta,"
                        " opciones, puntaje) VALUES (?, 1, '¿Cuánto es 2 + 2?', ?, ?, 2)",
                        (aid, "4" if aid == 3 else "b", "" if aid == 3 else "3\n4\n5"))
    cliente = TestClient(app=main.app, cookies={auth.COOKIE_NAME: auth.create_session(1)},
                         follow_redirects=False)
    return cliente, db, main


def _duplicar(cliente, activar: bool):
    datos = {"anio": "2027", "etiqueta": "2027", "instancias": ["1", "2", "3", "4", "5"]}
    if activar:
        datos["activar"] = "1"
    r = cliente.post("/admin/cursos/1/duplicar", data=datos)
    assert r.status_code == 303, r.text
    destino = urlparse(r.headers["location"])
    nueva = int(destino.path.rstrip("/").split("/")[-1])
    return nueva, unquote(parse_qs(destino.query).get("msg", [""])[0])


def _copias(db, nueva):
    with db.get_db() as con:
        return {r["name"]: dict(r) for r in
                con.execute("SELECT * FROM assignments WHERE edition_id = ?", (nueva,))}


@pytest.mark.parametrize("tabla, copia, no_copia", [
    ("assignments", "DUPLICAR_COPIA", "DUPLICAR_NO_COPIA"),
    ("course_editions", "DUPLICAR_CURSADA_COPIA", "DUPLICAR_CURSADA_NO_COPIA"),
])
def test_cada_columna_tiene_destino(lidia, tabla, copia, no_copia):
    """Una columna nueva tiene que decidir si viaja: si no, se pierde sin que nadie lo note."""
    _, db, main = lidia
    with db.get_db() as con:
        columnas = {r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")}
    copia, no_copia = set(getattr(main, copia)), set(getattr(main, no_copia))
    assert not copia & no_copia
    assert columnas == copia | no_copia, f"sin decidir: {sorted(columnas - copia - no_copia)}"


def test_viaja_el_programa_y_no_las_fechas_de_la_cursada(lidia):
    cliente, db, _ = lidia
    nueva, msg = _duplicar(cliente, activar=False)
    with db.get_db() as con:
        c = con.execute("SELECT * FROM course_editions WHERE id = ?", (nueva,)).fetchone()
    assert (c["programa"], c["programa_archivo"]) == ("Unidad 1. Redes.", "programa.docx")
    assert (c["fecha_inicio"] or "") == "" and (c["fecha_fin"] or "") == ""
    assert "con el mismo programa y 5 instancias en borrador" in msg


def test_la_copia_conserva_todos_los_ajustes(lidia):
    cliente, db, main = lidia
    nueva, msg = _duplicar(cliente, activar=False)
    with db.get_db() as con:
        originales = {r["name"]: dict(r) for r in
                      con.execute("SELECT * FROM assignments WHERE edition_id = 1")}
    copias = _copias(db, nueva)
    assert set(copias) == set(originales)
    for nombre, original in originales.items():
        copia = copias[nombre]
        distintos = {c: (original[c], copia[c]) for c in main.DUPLICAR_COPIA if original[c] != copia[c]}
        assert not distintos, f"{nombre}: {distintos}"
        assert copia["active"] == 0
        assert (copia["fecha_apertura"] or "") == "" and (copia["fecha_cierre"] or "") == ""
    with db.get_db() as con:
        items = con.execute("SELECT COUNT(*) n FROM assignment_items ai JOIN assignments a"
                            " ON a.id = ai.assignment_id WHERE a.edition_id = ?", (nueva,)).fetchone()["n"]
    assert items == 2
    assert "falta cargarlas en la cursada y en cada instancia" in msg


def test_copiar_activas_activa_solo_lo_que_se_podria_activar_desde_la_ficha(lidia):
    """Sin rúbrica no se activa, y el examen en la plataforma espera su hora de cierre."""
    cliente, db, _ = lidia
    nueva, msg = _duplicar(cliente, activar=True)
    activas = {nombre: c["active"] for nombre, c in _copias(db, nueva).items()}
    assert activas == {"Propuesta": 1, "Trabajo final": 1, "Parcial en papel": 1,
                       "Examen en la plataforma": 0, "Borrador sin rúbrica": 0}
    assert "5 instancias: 3 activas y 2 en borrador, porque les falta material" in msg


def test_la_ficha_no_activa_un_examen_en_la_plataforma_sin_hora_de_cierre(lidia):
    cliente, db, _ = lidia
    nueva, _ = _duplicar(cliente, activar=False)
    aid = _copias(db, nueva)["Examen en la plataforma"]["id"]
    ficha = {"consigna": "Elegí.", "item_enunciado": "¿Cuánto es 2 + 2?", "item_respuesta": "b",
             "item_opciones": "3\n4\n5", "item_puntaje": "2", "active": "1"}

    r = cliente.post(f"/admin/instancias/{aid}", data=ficha)
    assert "le falta la hora de cierre" in unquote(r.headers["location"])
    assert _copias(db, nueva)["Examen en la plataforma"]["active"] == 0

    with db.get_db() as con:  # lo que hace «Editar nombre, tipo y fechas» al cargar el cierre
        con.execute("UPDATE assignments SET fecha_cierre = '2027-03-01T21:00' WHERE id = ?", (aid,))
    r = cliente.post(f"/admin/instancias/{aid}", data=ficha)
    assert "err=" not in r.headers["location"]
    assert _copias(db, nueva)["Examen en la plataforma"]["active"] == 1


@pytest.mark.parametrize("con_programa, esperado", [
    (True, "creada a partir de Taller 2026, con el mismo programa. Las fechas"),
    (False, "creada a partir de Taller 2026, sin programa ni instancias. Las fechas"),
])
def test_duplicar_sin_instancias(lidia, con_programa, esperado):
    cliente, db, _ = lidia
    if not con_programa:
        with db.get_db() as con:
            con.execute("UPDATE course_editions SET programa = '', programa_archivo = '' WHERE id = 1")
    r = cliente.post("/admin/cursos/1/duplicar", data={"anio": "2027", "etiqueta": "2027"})
    msg = unquote(parse_qs(urlparse(r.headers["location"]).query)["msg"][0])
    assert esperado in msg

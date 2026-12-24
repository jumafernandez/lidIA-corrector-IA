"""Corregir sin trabar a los demás, y sin que la misma persona entregue dos veces a la vez."""
import ast
import asyncio
import pathlib
import sys
from types import SimpleNamespace

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

# Todo lo que puede quedarse esperando a un modelo, a la red o a un PDF largo.
LENTAS = {"answer_question", "explicar_errores", "generate_feedback", "leer_respuestas_faltantes",
          "puntuar_examen", "revisar_integridad", "split_items", "transcribe_images",
          "transcribir_hojas", "_corregir_choice", "_asentar_nota", "_examen_cerrar", "_avisar"}


def test_ninguna_ruta_asincrona_espera_al_modelo_trabando_la_aplicacion():
    """Una sola llamada directa adentro de un `async def` congela LidIA para todo el mundo."""
    arbol = ast.parse((RAIZ / "app/main.py").read_text(encoding="utf-8"))
    directas = [f"{f.name}: {c.func.id}"
                for f in ast.walk(arbol) if isinstance(f, ast.AsyncFunctionDef)
                for c in ast.walk(f)
                if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in LENTAS]
    assert directas == []


@pytest.fixture()
def main(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from app import main
    from app.db import init_db
    init_db()
    monkeypatch.setattr(main.auth, "current_user", lambda request: request.user)
    return main


def a_la_vez(main, *personas, aid="1"):
    """Lleva la cuenta de cuántos envíos estuvieron en curso al mismo tiempo."""
    async def correr():
        ahora, tope = 0, 0

        async def envio(persona):
            nonlocal ahora, tope
            pedido = SimpleNamespace(user=persona, path_params={"aid": aid})
            turno = main.un_envio_por_vez(pedido)
            await turno.__anext__()
            ahora += 1
            tope = max(tope, ahora)
            await asyncio.sleep(0.02)
            ahora -= 1
            await turno.aclose()

        await asyncio.gather(*(envio(p) for p in personas))
        return tope
    return asyncio.run(correr())


def persona(main, login, rol="student"):
    with main.get_db() as db:
        uid = db.execute(
            "INSERT INTO users (login, full_name, role, password_hash, created_at)"
            " VALUES (?, ?, ?, '!', '2026-01-01 00:00:00')", (login, login, rol)).lastrowid
    return {"id": uid, "role": rol}


def test_la_misma_persona_pasa_de_a_un_envio(main):
    ana = persona(main, "ana")
    assert a_la_vez(main, ana, ana, ana) == 1


def test_dos_personas_no_se_esperan(main):
    assert a_la_vez(main, persona(main, "ana"), persona(main, "beto")) == 2


def test_el_equipo_docente_comparte_el_turno(main):
    """Dos docentes pueden estar cargando el examen en papel del mismo estudiante."""
    assert a_la_vez(main, persona(main, "d1", "docente"), persona(main, "d2", "docente")) == 1


def test_el_turno_de_un_grupo_es_uno_solo(main):
    ana, beto = persona(main, "ana"), persona(main, "beto")
    with main.get_db() as db:
        curso = db.execute("INSERT INTO courses (name, created_at) VALUES ('C', '2026-01-01')").lastrowid
        ed = db.execute("INSERT INTO course_editions (course_id, anio, etiqueta, created_at)"
                        " VALUES (?, 2026, '2026', '2026-01-01')", (curso,)).lastrowid
        aid = db.execute("INSERT INTO assignments (edition_id, name, tipo, max_integrantes, created_at)"
                         " VALUES (?, 'TP', 'abierto', 2, '2026-01-01')", (ed,)).lastrowid
        grupo = db.execute("INSERT INTO grupos (assignment_id, created_at)"
                           " VALUES (?, '2026-01-01')", (aid,)).lastrowid
        for p in (ana, beto):
            db.execute("INSERT INTO grupo_miembros (grupo_id, user_id, assignment_id)"
                       " VALUES (?, ?, ?)", (grupo, p["id"], aid))
    assert a_la_vez(main, ana, beto, aid=str(aid)) == 1

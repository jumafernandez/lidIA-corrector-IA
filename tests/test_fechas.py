"""Las fechas de una instancia en el formulario donde se editan."""
import pathlib
import sys

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


@pytest.fixture()
def formulario(tmp_path, monkeypatch):
    """El HTML de «Editar nombre, tipo y fechas» de una instancia con las fechas que se pidan."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BASE_PATH", raising=False)
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from app import auth, db
    from app.main import app
    db.init_db()
    with db.get_db() as con:
        con.execute("INSERT INTO users (id, login, password_hash, full_name, role, active, created_at)"
                    " VALUES (1, 'coordinacion', '!', 'Coordinación', 'admin', 1, '')")
        con.execute("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
        con.execute("INSERT INTO course_editions (id, course_id, anio, etiqueta, created_at)"
                    " VALUES (1, 1, 2026, '2026', '')")
    cliente = TestClient(app, cookies={auth.COOKIE_NAME: auth.create_session(1)})

    def ver(apertura: str, cierre: str) -> str:
        with db.get_db() as con:
            con.execute("DELETE FROM assignments")
            con.execute("INSERT INTO assignments (id, edition_id, name, active, fecha_apertura,"
                        " fecha_cierre, created_at) VALUES (1, 1, 'Propuesta', 1, ?, ?, '')",
                        (apertura, cierre))
        return cliente.get("/admin/instancias/1/editar").text
    return ver


@pytest.mark.parametrize("guardada, se_ve", [
    ("2026-12-01", "2026-12-01T00:00"),          # sin hora: desde que empieza el día
    ("2026-12-01T18:30", "2026-12-01T18:30"),
    ("", ""),
])
def test_abre_se_ve_como_se_cumple(formulario, guardada, se_ve):
    assert f'name="fecha_apertura" value="{se_ve}"' in formulario(guardada, "")


@pytest.mark.parametrize("guardada, se_ve", [
    ("2026-12-28", "2026-12-28T23:59"),          # sin hora: hasta que termina el día
    ("2026-12-28T18:30", "2026-12-28T18:30"),
    ("", ""),
])
def test_cierra_se_ve_como_se_cumple(formulario, guardada, se_ve):
    assert f'name="fecha_cierre" value="{se_ve}"' in formulario("", guardada)

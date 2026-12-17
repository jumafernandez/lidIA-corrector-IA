"""El recordatorio de vencimiento: a quién le llega, cuándo, y que nunca llegue dos veces."""
import pathlib
import sqlite3
import sys
from datetime import datetime

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


@pytest.fixture()
def lidia(tmp_path, monkeypatch):
    """LidIA con una base vacía y un correo que anota en vez de mandar."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_URL", "https://ejemplo.test/lidia")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from app import db, recordatorios
    db.init_db()

    class Mundo:
        anda = True
        enviados = []

        def sql(self, consulta, *args):
            with db.get_db() as con:
                return con.execute(consulta, args).lastrowid

        def persona(self, login, **extra):
            datos = {"login": login, "full_name": f"{login.title()}, X", "apellido": login.title(),
                     "nombre": "X", "email": f"{login}@ejemplo.test", "role": "student",
                     "password_hash": "!", "created_at": "2026-01-01 00:00:00", **extra}
            uid = self.sql(f"INSERT INTO users ({','.join(datos)}) VALUES ({','.join('?' * len(datos))})",
                           *datos.values())
            self.sql("INSERT INTO enrollments (edition_id, user_id, created_at) VALUES (1, ?, '')", uid)
            return uid

        def entrega(self, uid, kind="final", status="pendiente", aid=1):
            return self.sql("INSERT INTO submissions (user_id, assignment_id, kind, status, created_at)"
                            " VALUES (?, ?, ?, ?, '2026-12-01 00:00:00')", uid, aid, kind, status)

        def correr(self, cuando="2026-12-25T07:03", **extra):
            """Corre la tarea en ese momento y devuelve a quiénes les escribió."""
            self.enviados.clear()
            recordatorios.correr(ahora=datetime.fromisoformat(cuando).replace(tzinfo=db.AR_TZ), **extra)
            return [correo.split("@")[0] for correo, _ in self.enviados]

    mundo = Mundo()

    def enviar(correo, mensaje):
        if mundo.anda:
            mundo.enviados.append((correo, mensaje))
        return mundo.anda, "prueba"
    monkeypatch.setattr(recordatorios.emailer, "enviar", enviar)
    mundo.sql("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
    mundo.sql("INSERT INTO course_editions (id, course_id, anio, etiqueta, created_at)"
              " VALUES (1, 1, 2026, '2026', '')")
    mundo.sql("INSERT INTO assignments (id, edition_id, name, active, fecha_cierre, recordar_dias, created_at)"
              " VALUES (1, 1, 'Propuesta', 1, '2026-12-28T23:59', 3, '')")
    return mundo


def test_solo_a_quien_le_falta(lidia):
    lidia.persona("nada")
    lidia.entrega(lidia.persona("preliminar"), "practica", "ok")
    lidia.entrega(lidia.persona("entregada"))
    lidia.entrega(lidia.persona("aprobada"), status="aprobada")
    lidia.entrega(lidia.persona("reabierta"), status="reabierta")
    assert lidia.correr() == ["nada", "preliminar", "reabierta"]


def test_una_sola_vez_aunque_la_tarea_corra_muchas(lidia):
    lidia.persona("ana")
    corridas = [lidia.correr(f"2026-12-{d}T{h:02d}:02") for d in range(20, 30) for h in range(24)]
    assert [c for c in corridas if c] == [["ana"]]


def test_sale_a_la_manana_del_dia_elegido(lidia):
    lidia.persona("ana")
    assert lidia.correr("2026-12-24T07:03") == []       # faltan cuatro días
    assert lidia.correr("2026-12-25T06:59") == []       # todavía no es la hora
    assert lidia.correr("2026-12-25T10:00") == []       # ya pasó
    assert lidia.correr("2026-12-25T09:59") == ["ana"]


def test_si_se_perdio_la_manana_sale_a_la_siguiente(lidia):
    lidia.persona("ana")
    assert lidia.correr("2026-12-27T07:00") == ["ana"]


def test_con_el_correo_caido_se_reintenta(lidia):
    lidia.persona("ana")
    lidia.anda = False
    assert lidia.correr("2026-12-25T07:00") == []
    lidia.anda = True
    assert lidia.correr("2026-12-25T08:00") == ["ana"]


def test_si_se_corre_la_fecha_se_avisa_la_nueva(lidia):
    lidia.persona("ana")
    assert lidia.correr() == ["ana"]
    lidia.sql("UPDATE assignments SET fecha_cierre = '2026-12-28T20:00'")   # mismo día, otra hora
    assert lidia.correr("2026-12-26T07:00") == []
    lidia.sql("UPDATE assignments SET fecha_cierre = '2027-01-10T23:59'")
    assert lidia.correr("2027-01-06T07:00") == []
    assert lidia.correr("2027-01-07T07:00") == ["ana"]


@pytest.mark.parametrize("cambio", [
    "UPDATE assignments SET recordar_dias = 0",                     # el equipo docente no lo manda
    "UPDATE users SET quiere_recordatorios = 0",                    # la persona los apagó
    "UPDATE users SET email = ''",
    "UPDATE users SET active = 0",
    "UPDATE enrollments SET active = 0",
    "UPDATE assignments SET active = 0",                            # en borrador
    "UPDATE course_editions SET active = 0",                        # cursada cerrada
    "UPDATE assignments SET fecha_cierre = ''",
    "UPDATE assignments SET fecha_cierre = 'cualquier cosa'",
    "UPDATE assignments SET fecha_cierre = '2026-12-25T07:00'",     # ya venció
    "UPDATE assignments SET fecha_apertura = '2026-12-25T18:00'",   # todavía no abrió
])
def test_cuando_no_corresponde_no_sale(lidia, cambio):
    lidia.persona("ana")
    lidia.sql(cambio)
    assert lidia.correr() == []


def test_al_equipo_docente_no_le_llega(lidia):
    lidia.persona("profe", role="docente")
    assert lidia.correr() == []


def test_la_definitiva_de_uno_vale_para_el_grupo(lidia):
    ana, beto, caro = (lidia.persona(n) for n in ("ana", "beto", "caro"))
    grupo = lidia.sql("INSERT INTO grupos (assignment_id, created_at) VALUES (1, '')")
    for uid in (ana, beto):
        lidia.sql("INSERT INTO grupo_miembros (grupo_id, user_id, assignment_id) VALUES (?, ?, 1)", grupo, uid)
    lidia.entrega(ana)
    assert lidia.correr() == ["caro"]


def test_forzar_no_le_escribe_a_toda_la_cursada(lidia):
    lidia.persona("ana"), lidia.persona("beto")
    assert lidia.correr("2026-12-25T15:00", forzar=True) == []
    assert lidia.correr("2026-12-25T15:00", forzar=True, solo="beto") == ["beto"]


def test_el_simulacro_no_manda_ni_anota(lidia):
    lidia.persona("ana")
    assert lidia.correr(dry_run=True) == []
    assert lidia.correr() == ["ana"]


def test_mientras_se_manda_la_base_queda_libre(lidia, monkeypatch, tmp_path):
    """Alguien puede estar entregando justo cuando salen los correos."""
    from app import recordatorios

    def enviar(correo, mensaje):
        otra = sqlite3.connect(tmp_path / "lidia.db", timeout=0)
        otra.execute("UPDATE users SET ultimo_ingreso = 'x'")
        otra.commit()
        otra.close()
        return True, ""
    monkeypatch.setattr(recordatorios.emailer, "enviar", enviar)
    lidia.persona("ana"), lidia.persona("beto")
    lidia.correr()


def test_un_cierre_a_las_cero_horas_es_el_dia_anterior(lidia):
    lidia.persona("ana")
    lidia.sql("UPDATE assignments SET fecha_cierre = '2026-12-28T00:00'")
    assert lidia.correr("2026-12-24T07:00") == ["ana"]
    _, (asunto, texto, html) = lidia.enviados[0]
    assert asunto == "«Propuesta» cierra en 3 días - Taller 2026"
    assert "el domingo 27/12/2026 a las 24:00" in texto and "el domingo 27/12/2026 a las 24:00" in html


def test_el_correo_dice_lo_que_le_falta_a_cada_quien(lidia):
    lidia.persona("nueva")
    preliminar = lidia.persona("preliminar", clave_fijada_at="2026-11-01 00:00:00")
    lidia.entrega(preliminar, "practica", "ok"), lidia.entrega(preliminar, "practica", "ok")
    lidia.correr()
    nueva, presentada = (texto for _, (_, texto, _) in lidia.enviados)
    assert "Falta tu entrega - " in nueva and "tu usuario es nueva" in nueva
    assert "ya presentaste 2 versiones preliminares" in presentada and "tu usuario" not in presentada
    for texto in (nueva, presentada):
        assert "https://ejemplo.test/lidia/panel/instancia/1" in texto
        assert "https://ejemplo.test/lidia/cuenta" in texto


def test_al_actualizar_lo_que_ya_existia_queda_apagado(tmp_path, monkeypatch):
    """Que se actualice el sistema no puede hacerle llegar un correo a nadie."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for m in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[m]
    from app import db
    db.init_db()
    with db.get_db() as con:
        con.execute("ALTER TABLE assignments DROP COLUMN recordar_dias")
        con.execute("ALTER TABLE users DROP COLUMN quiere_recordatorios")
        con.execute("DROP TABLE recordatorios")
        con.execute("INSERT INTO courses (id, name, created_at) VALUES (1, 'C', '')")
        con.execute("INSERT INTO course_editions (id, course_id, etiqueta, created_at) VALUES (1, 1, '2026', '')")
        con.execute("INSERT INTO assignments (edition_id, name, created_at) VALUES (1, 'TP', '')")
    db.init_db()
    with db.get_db() as con:
        assert con.execute("SELECT recordar_dias FROM assignments").fetchone()[0] == 0

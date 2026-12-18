"""Los recordatorios de vencimiento: a quién le llegan, qué días, y que ninguno se repita."""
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
        rechaza = ""          # una casilla que el servidor de correo no acepta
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
        ok = mundo.anda and correo.split("@")[0] != mundo.rechaza
        if ok:
            mundo.enviados.append((correo, mensaje))
        return ok, "prueba"
    monkeypatch.setattr(recordatorios.emailer, "enviar", enviar)
    mundo.sql("INSERT INTO courses (id, name, created_at) VALUES (1, 'Taller', '')")
    mundo.sql("INSERT INTO course_editions (id, course_id, anio, etiqueta, created_at)"
              " VALUES (1, 1, 2026, '2026', '')")
    mundo.sql("INSERT INTO assignments (id, edition_id, name, active, fecha_cierre, recordar_dias, created_at)"
              " VALUES (1, 1, 'Propuesta', 1, '2026-12-28T23:59', '3', '')")
    return mundo


def test_solo_a_quien_le_falta(lidia):
    lidia.persona("nada")
    lidia.entrega(lidia.persona("preliminar"), "practica", "ok")
    lidia.entrega(lidia.persona("entregada"))
    lidia.entrega(lidia.persona("aprobada"), status="aprobada")
    lidia.entrega(lidia.persona("reabierta"), status="reabierta")
    assert lidia.correr() == ["nada", "preliminar", "reabierta"]


@pytest.mark.parametrize("dias, salen", [
    ("3", ["25"]),
    ("3,1", ["25", "27"]),
    ("7,3,1,0", ["21", "25", "27", "28"]),
    ("", []),
])
def test_cada_uno_sale_una_vez_en_su_dia(lidia, dias, salen):
    """La tarea corre todas las horas de todos los días, como en el servidor."""
    lidia.persona("ana")
    lidia.sql("UPDATE assignments SET recordar_dias = ?", dias)
    corridas = {f"{d}T{h:02d}": lidia.correr(f"2026-12-{d}T{h:02d}:02")
                for d in range(15, 31) for h in range(24)}
    assert {c: a for c, a in corridas.items() if a} == {f"{d}T07": ["ana"] for d in salen}


def test_el_que_entrega_no_recibe_los_que_siguen(lidia):
    ana = lidia.persona("ana")
    lidia.persona("beto")
    lidia.sql("UPDATE assignments SET recordar_dias = '3,1'")
    assert lidia.correr("2026-12-25T07:00") == ["ana", "beto"]
    lidia.entrega(ana)
    assert lidia.correr("2026-12-27T07:00") == ["beto"]


def test_sale_a_la_manana_del_dia_elegido(lidia):
    lidia.persona("ana")
    assert lidia.correr("2026-12-24T07:03") == []       # faltan cuatro días
    assert lidia.correr("2026-12-25T06:59") == []       # todavía no es la hora
    assert lidia.correr("2026-12-25T10:00") == []       # ya pasó
    assert lidia.correr("2026-12-25T09:59") == ["ana"]


def test_el_que_se_agrega_cuando_su_dia_ya_paso_no_sale(lidia):
    lidia.persona("ana")
    lidia.sql("UPDATE assignments SET recordar_dias = ''")
    lidia.correr("2026-12-25T07:00")
    lidia.sql("UPDATE assignments SET recordar_dias = '7,3'")      # el 25 al mediodía
    assert [lidia.correr(f"2026-12-{d}T07:00") for d in (26, 27, 28)] == [[], [], []]


def test_si_el_servidor_estuvo_caido_sale_al_volver(lidia):
    lidia.persona("ana")
    lidia.correr("2026-12-24T07:00")
    assert lidia.correr("2026-12-25T15:00") == []       # volvió, pero a esta hora no se escribe
    assert lidia.correr("2026-12-26T07:00") == ["ana"]
    assert lidia.correr("2026-12-26T08:00") == []
    assert lidia.correr("2026-12-27T07:00") == []


def test_despues_de_un_corte_largo_llega_uno_solo(lidia):
    lidia.persona("ana")
    lidia.sql("UPDATE assignments SET recordar_dias = '7,5,3,1'")
    lidia.correr("2026-12-20T07:00")
    # Vuelve el 25, que además es el día del de tres días antes.
    assert [lidia.correr(f"2026-12-25T{h:02d}:00") for h in (7, 8, 9)] == [["ana"], [], []]
    assert lidia.correr("2026-12-26T07:00") == []
    assert lidia.correr("2026-12-27T07:00") == ["ana"]


def test_con_el_correo_caido_se_reintenta(lidia):
    lidia.persona("ana")
    lidia.anda = False
    assert lidia.correr("2026-12-25T07:00") == []
    lidia.anda = True
    assert lidia.correr("2026-12-25T08:00") == ["ana"]


def test_con_el_correo_caido_toda_la_manana_sale_al_otro_dia(lidia):
    lidia.persona("ana")
    lidia.correr("2026-12-24T07:00")
    lidia.anda = False
    assert [lidia.correr(f"2026-12-25T{h:02d}:00") for h in (7, 8, 9)] == [[], [], []]
    lidia.anda = True
    assert lidia.correr("2026-12-26T07:00") == ["ana"]


def test_una_casilla_que_falla_se_reintenta_solo_esa_manana(lidia):
    """Si una dirección mal cargada dejara el día abierto, lo agregado tarde saldría igual."""
    lidia.persona("ana"), lidia.persona("beto"), lidia.persona("caro")
    lidia.correr("2026-12-24T07:00")
    lidia.rechaza = "ana"
    assert [lidia.correr(f"2026-12-25T{h:02d}:00") for h in (7, 8)] == [["beto", "caro"], []]
    lidia.rechaza = ""
    assert lidia.correr("2026-12-26T07:00") == []


def test_si_se_corre_la_fecha_se_avisa_la_nueva(lidia):
    lidia.persona("ana")
    assert lidia.correr() == ["ana"]
    lidia.sql("UPDATE assignments SET fecha_cierre = '2026-12-28T20:00'")   # mismo día, otra hora
    assert lidia.correr("2026-12-26T07:00") == []
    lidia.sql("UPDATE assignments SET fecha_cierre = '2027-01-10T23:59'")
    assert lidia.correr("2027-01-06T07:00") == []
    assert lidia.correr("2027-01-07T07:00") == ["ana"]


def test_ponerle_hora_a_un_cierre_que_no_la_tenia_no_repite(lidia):
    """Guardar el formulario le pone 23:59 a un cierre guardado sin hora: es el mismo plazo."""
    lidia.sql("UPDATE assignments SET fecha_cierre = '2026-12-28'")
    lidia.persona("ana")
    assert lidia.correr() == ["ana"]
    lidia.sql("UPDATE assignments SET fecha_cierre = '2026-12-28T23:59'")
    assert lidia.correr("2026-12-25T08:03") == []


@pytest.mark.parametrize("cambio", [
    "UPDATE assignments SET recordar_dias = ''",                    # el equipo docente no lo manda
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
    lidia.correr("2026-12-24T07:00")
    assert lidia.correr("2026-12-25T15:00", forzar=True) == []
    assert lidia.correr("2026-12-25T15:00", forzar=True, solo="beto") == ["beto"]
    assert lidia.correr("2026-12-26T07:00") == ["ana"]      # probar con uno no da el día por hecho


def test_el_simulacro_no_manda_ni_anota(lidia):
    lidia.persona("ana")
    lidia.correr("2026-12-24T07:00")
    assert lidia.correr("2026-12-25T07:00", dry_run=True) == []
    assert lidia.correr("2026-12-26T07:00") == ["ana"]


def test_el_simulacro_dice_que_dias_salen(lidia):
    from app import recordatorios
    from app.db import AR_TZ
    lidia.persona("ana")
    lidia.entrega(lidia.persona("beto"))
    lidia.sql("UPDATE assignments SET recordar_dias = '7,3,1'")

    def informe(cuando):
        ahora = datetime.fromisoformat(cuando).replace(tzinfo=AR_TZ)
        return recordatorios.informe(recordatorios.correr(dry_run=True, ahora=ahora), ahora)[0]
    assert informe("2026-12-21T06:00") == (
        "Propuesta (Taller 2026): cierra el 28/12/2026 a las 23:59, recordatorio el 21/12/2026,"
        " el 25/12/2026, el 27/12/2026 a las 7; hoy le tocaría a 1 de 2; ya entregó: 1")
    assert "recordatorio el 25/12/2026, el 27/12/2026 a las 7" in informe("2026-12-21T10:00")
    assert "no queda ningún recordatorio por salir" in informe("2026-12-27T12:00")
    lidia.correr("2026-12-24T07:00")        # y el 25 el servidor estuvo caído todo el día
    assert "recordatorio el 26/12/2026, el 27/12/2026 a las 7" in informe("2026-12-26T06:00")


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


def test_el_correo_dice_si_despues_viene_otro(lidia):
    lidia.persona("ana")
    lidia.sql("UPDATE assignments SET recordar_dias = '7,3,1'")
    textos = []
    for d in (21, 25, 27):
        lidia.correr(f"2026-12-{d}T07:00")
        textos.append(lidia.enviados[0][1][1])
    assert "te lo recordamos de nuevo el viernes 25/12/2026." in textos[0]
    assert "te lo recordamos de nuevo el domingo 27/12/2026." in textos[1]
    assert "No hay otro recordatorio antes del cierre." in textos[2] and "de nuevo" not in textos[2]


def test_la_ficha_cuenta_personas_y_no_correos(lidia):
    from app import db, recordatorios
    ana = lidia.persona("ana")
    lidia.persona("beto")
    lidia.sql("UPDATE assignments SET recordar_dias = '3,1'")

    def enviados():
        with db.get_db() as con:
            return recordatorios.enviados(con, con.execute("SELECT * FROM assignments").fetchone())
    assert enviados() == 0
    lidia.correr("2026-12-25T07:00")
    lidia.entrega(ana)
    lidia.correr("2026-12-27T07:00")
    assert enviados() == 2
    lidia.sql("UPDATE assignments SET fecha_cierre = '2027-01-10T23:59'")
    assert enviados() == 0


@pytest.mark.parametrize("cuanto, unidad, guardado, frase", [
    (["3", "1"], ["1", "1"], "3,1", "3 días y 1 día antes"),
    (["1", "3", "1"], ["1", "1", "7"], "7,3,1", "1 semana, 3 días y 1 día antes"),
    (["2", "14", "3"], ["7", "1", "1"], "14,3", "2 semanas y 3 días antes"),    # el repetido va una vez
    (["1", "0"], ["1", "1"], "1,0", "1 día antes y el mismo día"),
    (["0"], ["1"], "0", "el mismo día"),
    ([], [], "", ""),
    (["", "x", "-2", "1.5", "366", "²", "4"], ["1", "1", "1", "1", "1", "1", "30"], "", ""),
])
def test_lo_que_se_elige_en_la_ficha(lidia, cuanto, unidad, guardado, frase):
    from app import recordatorios
    assert recordatorios.del_formulario(cuanto, unidad) == guardado
    assert recordatorios.en_palabras(guardado) == frase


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
        assert con.execute("SELECT recordar_dias FROM assignments").fetchone()[0] == ""

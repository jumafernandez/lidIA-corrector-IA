"""Markdown en pantalla: lo que escriben los modelos se tiene que ver como lo escribieron."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app.texto import md  # noqa: E402


def test_la_lista_pegada_al_parrafo_es_una_lista():
    assert md("Falta:\n- citar la fuente\n- explicar la figura").count("<li>") == 2


def test_la_sublista_con_dos_espacios_queda_adentro():
    h = md("- Resultados\n  - falta la tabla\n- Conclusiones")
    assert h.count("<ul>") == 2 and h.count("<li>") == 3


def test_a_estrella_no_abre_una_cursiva():
    assert "<em>" not in md("A* expande según h*(n), y h(n) ≤ h*(n) la hace admisible.")


def test_las_tablas_se_dibujan():
    assert "<table>" in md("| a | b |\n|---|---|\n| 1 | 2 |")


def test_el_html_ajeno_no_llega_vivo():
    h = md("<script>alert(1)</script> y <Figure size 1600x1200>\n\n[ver](javascript:alert(1))")
    assert "<script" not in h and "<Figure" not in h and 'href="javascript' not in h
    assert "&lt;Figure size 1600x1200&gt;" in h


def test_el_codigo_no_se_escapa_dos_veces():
    assert "<code>a &lt; b</code>" in md("`a < b`")

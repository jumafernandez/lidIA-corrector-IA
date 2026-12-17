"""Markdown → HTML, igual en la pantalla y en los correos."""
from markdown_it import MarkdownIt

# Lee Markdown como GitHub, que es como lo escriben los modelos: una lista pegada al renglón
# de arriba, sublistas con dos espacios, y A* sin que el asterisco abra una cursiva.
_LECTOR = MarkdownIt("commonmark", {"html": False}).enable("table")


def md(text: str) -> str:
    """Markdown → HTML, con el HTML crudo neutralizado (`html: False`).

    Lo que se renderiza acá lo escribió otra persona —un trabajo entregado, una consigna, una
    devolución—, así que ninguna etiqueta suya puede llegar viva a la página. Y no es una
    hipótesis: la salida de un notebook trae cosas como «<Figure size 1600x1200>», que no es
    HTML pero lo parece, y se comía todo lo que venía después.
    """
    return _LECTOR.render(text or "")

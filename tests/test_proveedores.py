"""Dos proveedores a la vez: uno corrige y otro lee las fotos de los exámenes.

Lo que no puede fallar en silencio es a cuál va cada pedido, porque la devolución sale igual
de prolija con el modelo equivocado.
"""
import base64
import io
import pathlib
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app import llm  # noqa: E402


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    for v in ("LLM_MODEL", "LLM_MODEL_FOTOS", "LLM_BASE_URL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")


def modelos():
    return llm.model_info()["model"], llm.model_info(fotos=True)["model"]


def test_un_solo_modelo_hace_todo(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1-mini")
    assert modelos() == ("gpt-4.1-mini", "gpt-4.1-mini")


def test_uno_corrige_y_otro_lee_las_fotos(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("LLM_MODEL_FOTOS", "gpt-4.1-mini")
    assert modelos() == ("claude-opus-5-5", "gpt-4.1-mini")


def test_cada_proveedor_mira_su_propia_clave(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("LLM_MODEL_FOTOS", "gpt-4.1-mini")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert not llm.model_info()["configured"]
    assert llm.model_info(fotos=True)["configured"]


def contestar(monkeypatch, stop_reason, texto="Hola"):
    """Reemplaza el cliente de Anthropic por uno que contesta siempre lo mismo."""
    import anthropic
    pedidos = []

    class Respuesta:
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def get_final_message(self):
            return SimpleNamespace(
                stop_reason=stop_reason, model="claude-opus-5-5",
                content=[SimpleNamespace(type="text", text=texto)],
                usage=SimpleNamespace(input_tokens=10, output_tokens=5,
                                      cache_read_input_tokens=0, cache_creation_input_tokens=0))

    def stream(**kwargs):
        pedidos.append(kwargs)
        return Respuesta()

    cliente = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **_: cliente)
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5-5")
    return pedidos


MENSAJES = [{"role": "system", "content": "Sos Lidia."}, {"role": "user", "content": "Hola"}]


def test_el_pedido_a_claude_lleva_el_sistema_aparte_y_sin_temperatura(monkeypatch):
    pedidos = contestar(monkeypatch, "end_turn")
    texto, modelo, _ = llm._pedir(MENSAJES, tope=100, espera=10)
    assert (texto, modelo) == ("Hola", "claude-opus-5-5")
    assert pedidos[0]["system"] == "Sos Lidia."
    assert [m["role"] for m in pedidos[0]["messages"]] == ["user"]
    assert "temperature" not in pedidos[0]


@pytest.mark.parametrize("motivo", ["refusal", "max_tokens"])
def test_una_respuesta_negada_o_cortada_no_pasa_por_devolucion(monkeypatch, motivo):
    contestar(monkeypatch, motivo, "### Lo que entreg")
    with pytest.raises(llm.LLMError):
        llm._pedir(MENSAJES, tope=100, espera=10)


def test_la_foto_grande_se_achica_y_se_endereza():
    """Anthropic rechaza las de más de 10 MB y no mira la orientación que guarda el celular."""
    from PIL import Image
    im = Image.new("RGB", (4000, 3000), "white")
    exif = im.getexif()
    exif[0x0112] = 6                      # «girar un cuarto de vuelta»
    b = io.BytesIO()
    im.save(b, "JPEG", exif=exif)
    _, b64 = llm._imagen_claude("image/jpeg", base64.b64encode(b.getvalue()).decode())
    ancho, alto = Image.open(io.BytesIO(base64.b64decode(b64))).size
    assert alto > ancho and alto == llm.LADO_CLAUDE


def test_la_primera_hoja_sin_su_marca_no_se_mezcla_con_la_segunda(monkeypatch):
    monkeypatch.setattr(llm, "transcribe_images", lambda fotos: "Uno\n\n=== HOJA 2 ===\n\nDos")
    assert llm.transcribir_hojas([("image/jpeg", b""), ("image/jpeg", b"")]) == ["Uno", "Dos"]

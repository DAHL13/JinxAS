import importlib
import sys
from unittest.mock import MagicMock

import pytest

# Mockear librerías pesadas para que pytest no las cargue ni consuma RAM
for nombre in (
    "whisper",
    "speech_recognition",
    "pygame",
    "edge_tts",
    "ollama",
    "sentence_transformers",
    "webview",
):
    sys.modules.setdefault(nombre, MagicMock())


def _mock_si_falta(nombre: str) -> None:
    try:
        importlib.import_module(nombre)
    except ImportError:
        sys.modules.setdefault(nombre, MagicMock())


for nombre in ("faiss", "thefuzz", "psutil"):
    _mock_si_falta(nombre)


@pytest.fixture(autouse=True)
def _aislar_sapi_local(request, monkeypatch):
    """Evita disparar PowerShell SAPI5 en tests que simulan fallos de red salvo marca sapi_local."""
    if request.node.get_closest_marker("sapi_local"):
        return
    mod = sys.modules.get("jinxas.voz")
    if mod is not None and hasattr(mod, "_generar_audio_sapi_windows"):
        monkeypatch.setattr(mod, "_generar_audio_sapi_windows", lambda texto, archivo_wav: False)


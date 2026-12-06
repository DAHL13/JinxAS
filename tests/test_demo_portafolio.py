"""
tests/test_demo_portafolio.py
=============================
Pruebas unitarias para el modo demo visual de portafolio (8 segundos sobre fondo oscuro).
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from jinxas import __main__ as main_module
from jinxas import demo as demo_module


def test_panel_html_contiene_modo_portafolio_oscuro_y_api():
    ui_dir = Path(__file__).resolve().parent.parent / "jinxas" / "ui"
    html = (ui_dir / "panel.html").read_text(encoding="utf-8")
    demo_js = (ui_dir / "demo_portafolio.js").read_text(encoding="utf-8")

    assert "body.portfolio-demo" in html
    assert "portfolio-wide" in html
    assert "grid-template-areas" in html
    assert "#0e1015" in html
    assert "demo_portafolio.js" in html
    assert "ciudad: 'Local'" in html

    assert "PORTFOLIO_LOGS" in demo_js
    assert "jinxUI.setModoPortafolio" in demo_js
    assert "jinxUI.renderDemoAt" in demo_js
    assert "jinxUI.iniciarDemoPortafolio" in demo_js
    assert "PORTFOLIO_DURATION = 8.0" in demo_js


def test_calcular_posicion_centrada_y_al_cargar_idempotente():
    class _Screen:
        width = 1920
        height = 1080

    with patch.object(demo_module.webview, "screens", [_Screen()]):
        assert demo_module.calcular_posicion_centrada(600, 880) == (660, 100)

    with patch.object(demo_module.webview, "screens", []):
        assert demo_module.calcular_posicion_centrada(600, 880) == (120, 60)

    ventana_mock = MagicMock()
    eventos_loaded: list = []

    class _LoadedHook:
        def __iadd__(self, fn):
            eventos_loaded.append(fn)
            return self

    ventana_mock.events.loaded = _LoadedHook()
    hilos_creados = []

    class _FakeThread:
        def __init__(self, target, daemon=True, name=""):
            self.target = target
            self.daemon = daemon
            self.name = name
            hilos_creados.append(self)

        def start(self):
            self.target()

    with patch.object(demo_module.webview, "create_window", return_value=ventana_mock), \
         patch.object(demo_module.webview, "start"), \
         patch.object(demo_module.webview, "screens", [_Screen()]), \
         patch.object(demo_module.threading, "Thread", _FakeThread), \
         patch.object(demo_module.time, "sleep"):
        demo_module.lanzar_demo_portafolio(delay_sec=0.1, auto_close_sec=0.2, loop=False)
        assert len(eventos_loaded) == 1
        eventos_loaded[0]()
        eventos_loaded[0]()  # segunda invocación debe ser ignorada (idempotente)

    assert len(hilos_creados) == 1
    ventana_mock.destroy.assert_called_once()
    js_calls = [c.args[0] for c in ventana_mock.evaluate_js.call_args_list]
    assert any("setModoPortafolio(true)" in s for s in js_calls)
    assert any("iniciarDemoPortafolio({ loop: false })" in s for s in js_calls)


def test_parseo_cli_y_enrutamiento_demo():
    args = main_module._parsear_args_cli(
        ["--demo", "--frameless", "--no-loop", "--width", "620", "--height", "900"]
    )
    assert args.demo is True
    assert args.frameless is True
    assert args.no_loop is True
    assert args.width == 620
    assert args.height == 900

    with patch("jinxas.demo.lanzar_demo_portafolio") as mock_demo, \
         patch.object(main_module, "verificar_ollama") as mock_ollama:
        main_module.main(["--demo", "--no-loop", "--frameless"])

    mock_ollama.assert_not_called()
    mock_demo.assert_called_once()
    kwargs = mock_demo.call_args.kwargs
    assert kwargs["frameless"] is True
    assert kwargs["loop"] is False


def test_lanzar_demo_portafolio_configura_ventana_oscura_y_evento_loaded():
    ventana_mock = MagicMock()
    eventos_loaded: list = []

    class _LoadedHook:
        def __iadd__(self, fn):
            eventos_loaded.append(fn)
            return self

    ventana_mock.events.loaded = _LoadedHook()

    with patch.object(demo_module.webview, "create_window", return_value=ventana_mock) as mock_create, \
         patch.object(demo_module.webview, "start") as mock_start, \
         patch.object(demo_module.webview, "screens", []):
        demo_module.lanzar_demo_portafolio(
            width=600,
            height=880,
            x=100,
            y=50,
            frameless=True,
            loop=False,
        )

    mock_create.assert_called_once()
    ck = mock_create.call_args.kwargs
    assert mock_create.call_args.args[0] == demo_module.TITULO_VENTANA_DEMO
    assert ck["background_color"] == demo_module.FONDO_NEUTRO_OSCURO
    assert ck["frameless"] is True
    assert ck["width"] == 600
    assert ck["height"] == 880
    assert len(eventos_loaded) == 1
    assert callable(eventos_loaded[0])
    mock_start.assert_called_once()

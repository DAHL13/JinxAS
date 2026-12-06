"""
tests/test_habla_panel.py
==========================
Pruebas para sincronizar la acción de hablar en el panel UI cada vez que Jinx
reproduce voz (reproducir_voz, reproducir_frases_streaming, streaming, repetir,
saludos y confirmaciones).
"""
from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from jinxas import __main__ as main_module
from jinxas import config, interfaz, voz


def test_panel_html_expone_set_hablando():
    ruta = Path(__file__).resolve().parent.parent / "jinxas" / "ui" / "panel.html"
    html = ruta.read_text(encoding="utf-8")
    assert "setHablando," in html
    assert "function setHablando(" in html
    assert "state.ttsActive === false" in html


def test_controlador_panel_set_hablando_y_sincronizar():
    ctrl = interfaz.ControladorPanel()
    ventana = MagicMock()
    ctrl.ventana = ventana

    ctrl.set_hablando(True)
    llamada_on = ventana.evaluate_js.call_args_list[-1].args[0]
    assert "window.jinxUI.setHablando(true" in llamada_on
    assert ctrl._hablando is True

    ventana.evaluate_js.reset_mock()
    ctrl.sincronizar()
    llamadas = [c.args[0] for c in ventana.evaluate_js.call_args_list]
    assert any("window.jinxUI.setHablando(true" in s for s in llamadas)

    ctrl.set_hablando(False, restaurar=False)
    llamada_off = ventana.evaluate_js.call_args_list[-1].args[0]
    assert "window.jinxUI.setHablando(false, false)" in llamada_off
    assert ctrl._hablando is False


def test_reproducir_voz_dispara_callbacks_habla_inicio_y_fin():
    eventos: list[str] = []

    def _on_inicio():
        eventos.append("inicio")

    def _on_fin():
        eventos.append("fin")

    def _fake_edge(texto, v, ruta):
        Path(ruta).write_bytes(b"MP3")

    def _cerrar_coro(coro, *args, **kwargs):
        if hasattr(coro, "close"):
            coro.close()

    voz.establecer_callbacks_habla(_on_inicio, _on_fin)
    try:
        with patch("jinxas.voz.asyncio.run", side_effect=_cerrar_coro), \
             patch("jinxas.voz.asyncio.wait_for", new=_cerrar_coro), \
             patch("jinxas.voz.pygame.mixer.get_init", return_value=True), \
             patch("jinxas.voz.pygame.mixer.music") as mock_music, \
             patch("jinxas.voz.os.remove"):
            mock_music.play.side_effect = lambda: eventos.append("play")
            mock_music.get_busy.side_effect = [True, False]
            voz.reproducir_voz("Hola prueba")
    finally:
        voz.establecer_callbacks_habla(None, None)

    assert eventos == ["inicio", "play", "fin"]


def test_reproducir_frases_streaming_dispara_callbacks_una_vez():
    eventos: list[str] = []

    def _fake_wait_for(coro, timeout=None):
        coro.close()
        return None

    def _fake_run(coro):
        return None

    voz.establecer_callbacks_habla(
        lambda: eventos.append("inicio"),
        lambda: eventos.append("fin"),
    )
    try:
        with patch("jinxas.voz.asyncio.wait_for", new=_fake_wait_for), \
             patch("jinxas.voz.asyncio.run", side_effect=_fake_run), \
             patch("jinxas.voz.pygame.mixer.get_init", return_value=True), \
             patch("jinxas.voz.pygame.mixer.music") as mock_music, \
             patch("jinxas.voz.os.remove"):
            mock_music.play.side_effect = lambda: eventos.append("play")
            mock_music.get_busy.side_effect = [False, False]
            voz.reproducir_frases_streaming(["Uno.", "Dos."])
    finally:
        voz.establecer_callbacks_habla(None, None)

    assert eventos == ["inicio", "play", "play", "fin"]


def test_bucle_voz_secundario_anima_habla_en_dime_streaming_y_repetir(monkeypatch):
    detener = threading.Event()
    panel_mock = MagicMock()
    panel_mock.evento_reinicio = None
    panel_mock.evento_regenerar = None
    api_js = interfaz.ApiPanel()
    ev_reg = threading.Event()

    pasos_espera = iter([True, True])
    comandos_stt = iter(["hola", "salir"])

    def _fake_esperar(*args, **kwargs):
        return next(pasos_espera)

    def _fake_reproducir_voz(texto, voz_tts=None, on_start=None):
        inicio, fin = voz._ON_HABLA_INICIO, voz._ON_HABLA_FIN
        if callable(on_start):
            on_start()
        if callable(inicio):
            inicio()
        if callable(fin):
            fin()

    def _fake_rfs(frases_iter, on_start=None, **kwargs):
        for _ in frases_iter:
            pass
        if callable(on_start):
            on_start()
        inicio, fin = voz._ON_HABLA_INICIO, voz._ON_HABLA_FIN
        if callable(inicio):
            inicio()
        if callable(fin):
            fin()
        ev_reg.set()

    def _fake_stream(ctx):
        yield {"message": {"role": "assistant", "content": "Respuesta stream."}}

    monkeypatch.setattr(config, "STREAMING", True)
    monkeypatch.setattr(config, "ATAJOS", False)

    with patch("jinxas.__main__.construir_indice", return_value=0), \
         patch("jinxas.__main__.esperar_palabra_activacion", side_effect=_fake_esperar), \
         patch("jinxas.__main__.escuchar_y_transcribir", side_effect=lambda **kw: next(comandos_stt)), \
         patch("jinxas.__main__.procesar_pensamiento_stream", side_effect=_fake_stream), \
         patch("jinxas.__main__.reproducir_voz", side_effect=_fake_reproducir_voz), \
         patch("jinxas.__main__.reproducir_frases_streaming", side_effect=_fake_rfs), \
         patch("jinxas.__main__.time.sleep"):
        main_module.bucle_voz_secundario(
            detener=detener,
            panel=panel_mock,
            api_js=api_js,
            evento_reinicio=threading.Event(),
            evento_regenerar=ev_reg,
        )

    # Debe haberse llamado set_hablando(True) para: "Dime" (turno 1), streaming, "Repetir", "Dime" (turno 2), "Hasta luego."
    llamadas_true = [c for c in panel_mock.set_hablando.call_args_list if c.args == (True,)]
    assert len(llamadas_true) == 5
    # Al finalizar el bucle los callbacks globales quedan limpios
    assert voz._ON_HABLA_INICIO is None
    assert voz._ON_HABLA_FIN is None

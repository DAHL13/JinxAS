"""
demo.py — Modo Demo Visual de Portafolio (8 segundos) para JinxAS.

Lanza el mini-widget nativo (`pywebview`) sobre un fondo neutro oscuro sin
requerir micrófono ni servidor Ollama activo, ejecutando de forma fluida la
secuencia de 3 interacciones clave:
  1. Escucha pasiva offline (Centinela) y captura Whisper STT.
  2. Razonamiento local con búsqueda RAG (FAISS) y ejecución de herramienta.
  3. Síntesis vocal neural con lip-sync 16-bit, respuesta y telemetría TTFA.
"""
from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
import webview

from jinxas import config
from jinxas.interfaz import ApiPanel, ControladorPanel

TITULO_VENTANA_DEMO = "JinxAS — Portfolio Demo"
FONDO_NEUTRO_OSCURO = "#0e1015"


def calcular_posicion_centrada(ancho: int, alto: int) -> tuple[int, int]:
    """Calcula coordenadas (x, y) centradas en la pantalla principal (Windows/genérico)."""
    try:
        screens = webview.screens
        if screens:
            s = screens[0]
            x = max(0, int((s.width - ancho) // 2))
            y = max(0, int((s.height - alto) // 2))
            return x, y
    except Exception:
        pass
    return 120, 60


def lanzar_demo_portafolio(
    width: int = 600,
    height: int = 880,
    x: int | None = None,
    y: int | None = None,
    frameless: bool = False,
    loop: bool = True,
    on_top: bool = False,
    delay_sec: float = 0.0,
    auto_close_sec: float | None = None,
) -> None:
    """Inicia la ventana pywebview en modo portafolio oscuro y dispara la secuencia de 8 s."""
    config.configurar_utf8()

    if x is None or y is None:
        cx, cy = calcular_posicion_centrada(width, height)
        if x is None:
            x = cx
        if y is None:
            y = cy

    ruta_panel = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "panel.html")
    api_js = ApiPanel()
    panel = ControladorPanel()

    ventana = webview.create_window(
        TITULO_VENTANA_DEMO,
        ruta_panel,
        js_api=api_js,
        width=width,
        height=height,
        x=x,
        y=y,
        resizable=not frameless,
        min_size=(420, 640),
        frameless=frameless,
        easy_drag=True,
        on_top=on_top,
        background_color=FONDO_NEUTRO_OSCURO,
    )
    panel.vincular_ventana(ventana, auto_sincronizar=False)
    inicio_unico = threading.Lock()

    def _al_cargar() -> None:
        if not inicio_unico.acquire(blocking=False):
            return
        try:
            panel.enviar_configuracion()
            panel._eval(
                "if (window.jinxUI && window.jinxUI.setModoPortafolio) {"
                " window.jinxUI.setModoPortafolio(true);"
                " window.jinxUI.renderDemoAt && window.jinxUI.renderDemoAt(0);"
                "}"
            )
            print(f"JINX_DEMO_READY x={x} y={y} w={width} h={height}", flush=True)

            def _arrancar_secuencia() -> None:
                if delay_sec > 0:
                    time.sleep(delay_sec)
                loop_js = "true" if loop else "false"
                panel._eval(
                    f"if (window.jinxUI && window.jinxUI.iniciarDemoPortafolio) {{"
                    f" window.jinxUI.iniciarDemoPortafolio({{ loop: {loop_js} }});"
                    f"}}"
                )
                if auto_close_sec and auto_close_sec > 0:
                    time.sleep(auto_close_sec)
                    with contextlib.suppress(Exception):
                        ventana.destroy()

            threading.Thread(target=_arrancar_secuencia, daemon=True, name="demo-runner").start()
        except Exception as exc:
            logging.warning("[DEMO] Error al inicializar vista de portafolio: %s", exc)

    ventana.events.loaded += _al_cargar
    webview.start()

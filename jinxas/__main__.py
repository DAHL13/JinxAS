import argparse
import inspect
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
import webview
import ollama
from jinxas import config
from jinxas.registro import REGISTRO
from jinxas.percepcion import (
    escuchar_y_transcribir,
    esperar_palabra_activacion,
    precargar_modelos,
    MicrofonoNoDisponible,
)
from jinxas.cerebro import (
    configurar_timeout_ollama,
    procesar_pensamiento,
    procesar_pensamiento_stream,
)
from jinxas.voz import (
    cerrar_audio,
    establecer_callbacks_habla,
    establecer_evento_detener,
    extraer_frases,
    reproducir_frases_streaming,
    reproducir_voz,
)
from jinxas.memoria_rag import construir_indice, obtener_cantidad_fragmentos
from jinxas import interfaz as _interfaz_mod
from jinxas.interfaz import ControladorPanel, WebViewLogHandler, ApiPanel
from jinxas.metricas import medir, CronometroTurno
from jinxas.comandos import es_comando, normalizar, COMANDOS_SALIDA, COMANDOS_REINICIO
from jinxas.conversacion import recortar
from jinxas.orquestador import (
    ejecutar_turno_clasico,
    ejecutar_turno_stream,
    envolver_resultado_tool as envolver_resultado_tool,
    extraer_llamada as _extraer_llamada,  # noqa: F401
)
from jinxas.config import (
    MODELO_WHISPER,
    PALABRA_ACTIVACION,
    PHRASE_TIME_LIMIT,
    SYSTEM_PROMPT,
    TIEMPO_MAXIMO_ESCUCHA,
    configurar_utf8,
)

def configurar_logging() -> None:
    """Configura logging rotativo en archivo y consola de forma idempotente."""
    log_dir = os.path.join(
        getattr(config, "_BASE_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "logs",
    )
    os.makedirs(log_dir, exist_ok=True)
    ruta_log = os.path.abspath(os.path.join(log_dir, "jinx.log"))

    raiz = logging.getLogger()
    raiz.setLevel(config.NIVEL_LOG)
    fmt = logging.Formatter("%(asctime)s %(levelname)s - %(message)s")

    ya_archivo = any(
        isinstance(h, RotatingFileHandler) and os.path.abspath(getattr(h, "baseFilename", "")) == ruta_log
        for h in raiz.handlers
    )
    if not ya_archivo:
        handler_archivo = RotatingFileHandler(ruta_log, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler_archivo.setFormatter(fmt)
        raiz.addHandler(handler_archivo)

    ya_consola = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
        for h in raiz.handlers
    )
    if not ya_consola:
        handler_consola = logging.StreamHandler()
        handler_consola.setFormatter(fmt)
        raiz.addHandler(handler_consola)

    # Evitar ruido de trazas HTTP internas de httpx/Ollama en nivel INFO
    logging.getLogger("httpx").setLevel(logging.WARNING)


# Instancia global del controlador de UI con eventos de control (F6-02, F6-04).
# panel.ventana se asigna desde __main__ después de create_window().
evento_reinicio = threading.Event()
evento_regenerar = threading.Event()
panel = ControladorPanel(evento_reinicio=evento_reinicio, evento_regenerar=evento_regenerar)
detener = threading.Event()

# FUNCIONES_DISPONIBLES se construye desde REGISTRO para mantener
# herramientas.py y memoria.py como única fuente de verdad (F4-06).
FUNCIONES_DISPONIBLES: dict[str, object] = {nombre: e["fn"] for nombre, e in REGISTRO.items()}


def ejecutar_herramienta(nombre: str, argumentos: dict | None = None) -> str:
    fn = FUNCIONES_DISPONIBLES.get(nombre)
    if fn is None:
        return f"Herramienta no permitida: {nombre}"
    try:
        sig = inspect.signature(fn).parameters
        args_filtrados = {}
        for k, v in (argumentos or {}).items():
            if k in sig:
                args_filtrados[k] = v
            else:
                logging.warning("Argumento ignorado para %s: %s", nombre, k)
        return str(fn(**args_filtrados))
    except TypeError as e:
        return f"Argumentos inválidos para {nombre}: {e}"
    except Exception:
        logging.exception("Fallo en %s", nombre)
        return f"Error al ejecutar {nombre}."


_ejecutar_herramienta = ejecutar_herramienta


def confirmar_accion(pregunta: str) -> bool:
    """F5-03: Reproduce una pregunta de confirmación por voz, escucha la respuesta
    y devuelve True solo si la respuesta normalizada coincide con afirmaciones claras.
    Diseñada para ser usada por herramientas críticas antes de ejecutar acciones
    irreversibles (p. ej. borrar notas, enviar correos)."""
    _AFIRMACIONES = {"si", "claro", "dale", "adelante", "confirmo"}
    panel_actual = _interfaz_mod.panel or globals().get("panel")
    try:
        reproducir_voz(pregunta)
        if panel_actual:
            panel_actual.actualizar_estado(2)
        respuesta = escuchar_y_transcribir(
            modelo=MODELO_WHISPER,
            tiempo_maximo=TIEMPO_MAXIMO_ESCUCHA,
            phrase_time_limit=PHRASE_TIME_LIMIT,
        )
        if not respuesta:
            return False
        return normalizar(respuesta.strip()) in _AFIRMACIONES
    except Exception as e:
        logging.error("[CONFIRMAR] Error al escuchar confirmación: %s", e)
        return False
    finally:
        if panel_actual:
            panel_actual.actualizar_estado(3)


def ejecutar_turno_streaming(
    texto_usuario: str,
    contexto: list,
    tiempos: dict,
    cronometro,
    panel=None,
) -> str:
    """Delega el turno streaming en el orquestador conservando puntos de parcheo públicos."""
    return ejecutar_turno_stream(
        texto_usuario=texto_usuario,
        contexto=contexto,
        tiempos=tiempos,
        cronometro=cronometro,
        stream_fn=procesar_pensamiento_stream,
        ejecutar_fn=ejecutar_herramienta,
        extraer_frases_fn=extraer_frases,
        reproducir_stream_fn=reproducir_frases_streaming,
        panel=panel,
    )


def ejecutar_turno(contexto: list, panel=None, tiempos: dict | None = None) -> str:
    """Delega el turno clásico en el orquestador conservando puntos de parcheo públicos."""
    return ejecutar_turno_clasico(
        contexto=contexto,
        pensar_fn=procesar_pensamiento,
        ejecutar_fn=ejecutar_herramienta,
        panel=panel,
        tiempos=tiempos,
    )

def procesar_eventos_panel(contexto, evento_reinicio, evento_regenerar, api_js, panel) -> tuple[list, bool]:
    """Devuelve (contexto, manejado). manejado=True si debe hacerse `continue` en el bucle."""
    if evento_reinicio and evento_reinicio.is_set() is True:
        evento_reinicio.clear()
        logging.info("[PANEL] Reinicio de memoria solicitado desde el panel UI (Emergency Flush)...")
        contexto = [{"role": "system", "content": SYSTEM_PROMPT}]
        if api_js is not None and hasattr(api_js, "contexto"):
            api_js.contexto = contexto
        reproducir_voz("Memoria reiniciada.")
        if panel and hasattr(panel, "actualizar_respuesta"):
            panel.actualizar_respuesta("Memoria reiniciada.", 0)
        return contexto, True

    if evento_regenerar and evento_regenerar.is_set() is True:
        evento_regenerar.clear()
        logging.info("[PANEL] Regeneración de respuesta solicitada desde el panel UI...")
        ultimo_asistente = next(
            (m["content"] for m in reversed(contexto) if m.get("role") == "assistant" and m.get("content")),
            None,
        )
        if ultimo_asistente:
            reproducir_voz(ultimo_asistente)
        return contexto, True

    return contexto, False


def _resetear_satelites_reposo(panel) -> None:
    if not panel:
        return
    panel.actualizar_satelite(2, 1, "Transcriptor", "En reposo")
    panel.actualizar_satelite(2, 2, "Buffer Audio", "Vacío")
    panel.actualizar_satelite(3, 2, "Herramientas", "Ninguna activa")


def _manejar_fallo_micro(
    fallos_micro: int,
    etiqueta: str,
    error: Exception,
    detener: threading.Event,
) -> tuple[int, bool]:
    """Incrementa fallos de micrófono y aplica backoff exponencial. Devuelve (fallos, debe_apagar)."""
    fallos_micro += 1
    logging.error("[MICRO] %s (#%d): %s", etiqueta, fallos_micro, error)
    if fallos_micro >= 5:
        reproducir_voz("Fallo de micrófono. Me apago.")
        detener.set()
        return fallos_micro, True
    time.sleep(min(2 ** fallos_micro, 30))
    return fallos_micro, False


def _ejecutar_y_hablar_turno(
    texto_reconocido: str,
    contexto: list,
    tiempos: dict,
    cronometro: CronometroTurno,
    inicio_turno: float,
    panel,
    estado_voz: dict,
) -> str:
    """Ejecuta el turno (streaming o clásico) y gestiona su salida vocal y panel."""
    if config.STREAMING:
        if panel:
            panel.actualizar_estado(3)
            panel.actualizar_satelite(3, 1, "Inferencia", "Streaming...")
        estado_voz["mantener"] = True
        try:
            texto_final = ejecutar_turno_streaming(texto_reconocido, contexto, tiempos, cronometro, panel)
            if "tts" not in tiempos:
                latencia_ms = int((time.time() - inicio_turno) * 1000)
                if panel:
                    panel.actualizar_respuesta(texto_final, latencia_ms)
                    panel.actualizar_satelite(4, 1, "Síntesis TTS", "Procesando audio")
                with medir("tts", tiempos):
                    reproducir_voz(texto_final, on_start=cronometro.marcar_primer_audio)
            cronometro.finalizar_turno()
            logging.info("[TURNO] Respuesta Jinx [STR]: %d caracteres", len(texto_final))
            logging.debug("[RESPUESTA_DEBUG] Jinx [STR]: %s", texto_final)
            ttfa_display = int(cronometro.ttfa_ms) if cronometro.ttfa_ms > 0 else int((time.time() - inicio_turno) * 1000)
            if panel:
                panel.actualizar_respuesta(texto_final, ttfa_display)
            return texto_final
        finally:
            estado_voz["mantener"] = False

    texto_final = ejecutar_turno(contexto, panel=panel, tiempos=tiempos)
    latencia_ms = int((time.time() - inicio_turno) * 1000)
    if panel:
        panel.actualizar_respuesta(texto_final, latencia_ms)
        panel.actualizar_satelite(4, 1, "Síntesis TTS", "Procesando audio")
    logging.info("[TURNO] Respuesta Jinx: %d caracteres", len(texto_final))
    logging.debug("[RESPUESTA_DEBUG] Jinx: %s", texto_final)
    logging.info("Jinx respondiendo con voz...")
    estado_voz["mantener"] = True
    try:
        with medir("tts", tiempos):
            reproducir_voz(texto_final, on_start=cronometro.marcar_primer_audio)
    finally:
        estado_voz["mantener"] = False
    cronometro.finalizar_turno()
    return texto_final


def _publicar_cierre_turno(
    texto_final: str,
    tiempos: dict,
    cronometro: CronometroTurno,
    inicio_turno: float,
    panel,
) -> None:
    """Actualiza panel y logs con las métricas finales tras completar un turno."""
    latencia_ms = int((time.time() - inicio_turno) * 1000)
    if panel:
        panel.actualizar_estado(5)
    time.sleep(0.8)  # Purga el buffer del micrófono y evita captura de eco

    ttfa_display = int(cronometro.ttfa_ms) if cronometro.ttfa_ms > 0 else latencia_ms
    if panel:
        panel.actualizar_respuesta(texto_final, ttfa_display)
    tiempos["ttfa"] = cronometro.ttfa_ms
    tiempos["total"] = cronometro.turno_ms
    tiempos.setdefault("tok_sec", 0.0)
    logging.info("[METRICA_HONESTA] TTFA: %.0f ms | Turno total: %.0f ms", cronometro.ttfa_ms, cronometro.turno_ms)
    logging.info("[TURNO] %s", {k: round(v) for k, v in tiempos.items()})
    if panel:
        panel.actualizar_tiempos(tiempos)
    _resetear_satelites_reposo(panel)


def _registrar_callbacks_voz(panel, estado_voz: dict, detener: threading.Event) -> None:
    def _on_habla_inicio():
        if not panel:
            return
        if hasattr(panel, "set_hablando"):
            panel.set_hablando(True)
        else:
            panel.actualizar_estado(4)
        panel.actualizar_satelite(4, 2, "Pygame Mixer", "Reproduciendo audio...")

    def _on_habla_fin():
        if not panel:
            return
        panel.actualizar_satelite(4, 2, "Pygame Mixer", "En espera")
        if hasattr(panel, "set_hablando"):
            panel.set_hablando(False, restaurar=not estado_voz["mantener"])

    establecer_callbacks_habla(_on_habla_inicio, _on_habla_fin)
    establecer_evento_detener(detener)


def _lanzar_indexacion_rag_bg(panel) -> None:
    def _construir_indice_bg():
        logging.info("[RAG] Cargando bóveda de Obsidian en segundo plano...")
        construir_indice(panel=panel)
        logging.info("[RAG] Índice listo en segundo plano.")
        cantidad = obtener_cantidad_fragmentos()
        if panel:
            panel.actualizar_satelite(3, 3, "Memoria RAG", f"{cantidad} fragmentos listos")

    threading.Thread(target=_construir_indice_bg, daemon=True, name="rag-indexer").start()


def _procesar_instruccion_voz(
    texto_reconocido: str,
    contexto: list,
    tiempos: dict,
    cronometro: CronometroTurno,
    inicio_turno: float,
    detener: threading.Event,
    panel,
    api_js,
    estado_voz: dict,
) -> tuple[list, bool]:
    """Procesa una instrucción transcrita. Devuelve (contexto_actualizado, debe_salir)."""
    if es_comando(texto_reconocido, COMANDOS_SALIDA):
        logging.info("Cerrando asistente Jinx...")
        reproducir_voz("Hasta luego.")
        detener.set()
        return contexto, True

    if es_comando(texto_reconocido, COMANDOS_REINICIO):
        logging.info("Reiniciando memoria de conversación...")
        contexto = [{"role": "system", "content": SYSTEM_PROMPT}]
        if api_js is not None:
            api_js.contexto = contexto
        reproducir_voz("Memoria borrada. ¿De qué hablamos ahora?")
        time.sleep(0.8)
        return contexto, False

    if panel:
        panel.actualizar_estado(3)
        panel.actualizar_satelite(3, 1, "Inferencia", "Generando respuesta...")
    logging.info("Procesando turno (%d caracteres)...", len(texto_reconocido))
    logging.debug('Procesando respuesta para: "%s"...', texto_reconocido)
    contexto.append({"role": "user", "content": texto_reconocido})
    contexto = recortar(contexto)
    if panel:
        panel.actualizar_satelite(3, 1, "Contexto RAM", f"{len(contexto)} mensajes")
    if api_js is not None:
        api_js.contexto = contexto

    texto_final = _ejecutar_y_hablar_turno(
        texto_reconocido, contexto, tiempos, cronometro, inicio_turno, panel, estado_voz
    )
    _publicar_cierre_turno(texto_final, tiempos, cronometro, inicio_turno, panel)
    return contexto, False


def _resolver_dependencias_bucle(detener, panel, evento_reinicio, evento_regenerar):
    if detener is None:
        detener = threading.Event()
    if panel is None:
        from jinxas.interfaz import panel as panel_instancia
        panel = panel_instancia or globals().get("panel")
    if evento_reinicio is None and panel is not None:
        evento_reinicio = getattr(panel, "evento_reinicio", None)
    if evento_regenerar is None and panel is not None:
        evento_regenerar = getattr(panel, "evento_regenerar", None)
    return detener, panel, evento_reinicio, evento_regenerar


def _ejecutar_iteracion_voz(
    contexto: list,
    fallos_micro: int,
    detener: threading.Event,
    panel,
    api_js,
    evento_reinicio,
    evento_regenerar,
    estado_voz: dict,
) -> tuple[list, int, bool]:
    """Ejecuta una iteración del bucle principal de voz. Retorna (contexto, fallos, salir)."""
    contexto, manejado = procesar_eventos_panel(contexto, evento_reinicio, evento_regenerar, api_js, panel)
    if manejado:
        return contexto, fallos_micro, False

    if panel:
        panel.actualizar_estado(1)
    _resetear_satelites_reposo(panel)
    logging.info("Esperando palabra de activación 'Jinx'...")
    try:
        activado = esperar_palabra_activacion(
            PALABRA_ACTIVACION,
            evento_apagar=detener,
            panel=panel,
            eventos_interrupcion=(evento_reinicio, evento_regenerar),
        )
    except MicrofonoNoDisponible as e:
        fallos_micro, apagar = _manejar_fallo_micro(fallos_micro, "Fallo de micrófono", e, detener)
        return contexto, fallos_micro, apagar
    if not activado:
        return contexto, 0, detener.is_set()

    inicio_turno = time.time()
    tiempos: dict = {}
    cronometro = CronometroTurno()
    cronometro.t_inicio_turno = time.perf_counter()

    logging.info("¡Despierta!")
    reproducir_voz("Dime")
    time.sleep(0.3)

    if panel:
        panel.actualizar_estado(2)
    logging.info("Escuchando tu comando...")
    try:
        with medir("stt", tiempos):
            texto_usuario = escuchar_y_transcribir(
                modelo=MODELO_WHISPER,
                tiempo_maximo=TIEMPO_MAXIMO_ESCUCHA,
                phrase_time_limit=PHRASE_TIME_LIMIT,
                initial_prompt=config.PROMPT_INICIAL_WHISPER,
                evento_apagar=detener,
                panel=panel,
            )
    except MicrofonoNoDisponible as e:
        fallos_micro, apagar = _manejar_fallo_micro(fallos_micro, "Fallo de micrófono en comando", e, detener)
        return contexto, fallos_micro, apagar
    cronometro.marcar_fin_usuario()

    texto_reconocido = (texto_usuario or "").strip()
    if not texto_reconocido:
        logging.info("No se detectó ninguna instrucción clara. Reintentando...")
        _resetear_satelites_reposo(panel)
        return contexto, 0, False

    contexto, salir = _procesar_instruccion_voz(
        texto_reconocido, contexto, tiempos, cronometro, inicio_turno, detener, panel, api_js, estado_voz
    )
    return contexto, 0, salir


def bucle_voz_secundario(
    detener: threading.Event = None,
    panel=None,
    api_js=None,
    evento_reinicio: threading.Event = None,
    evento_regenerar: threading.Event = None,
):
    detener, panel, evento_reinicio, evento_regenerar = _resolver_dependencias_bucle(
        detener, panel, evento_reinicio, evento_regenerar
    )
    logging.info("Jinx Asistente arrancado. Di 'salir', 'apagar' o 'detener' para cerrar.")
    _lanzar_indexacion_rag_bg(panel)

    contexto = [{"role": "system", "content": SYSTEM_PROMPT}]
    if api_js is not None:
        api_js.contexto = contexto

    fallos_micro = 0
    estado_voz = {"mantener": False}
    _registrar_callbacks_voz(panel, estado_voz, detener)

    try:
        while not detener.is_set():
            try:
                contexto, fallos_micro, salir = _ejecutar_iteracion_voz(
                    contexto, fallos_micro, detener, panel, api_js, evento_reinicio, evento_regenerar, estado_voz
                )
                if salir:
                    break
            except KeyboardInterrupt:
                logging.info("Cerrando asistente Jinx...")
                detener.set()
                break
            except Exception as e:
                logging.error("Ocurrió un error en el ciclo principal: %s", e)
                time.sleep(2)
    finally:
        establecer_callbacks_habla(None, None)
        establecer_evento_detener(None)

    try:
        if panel and getattr(panel, "ventana", None):
            panel.ventana.destroy()
    except Exception:
        pass


def verificar_ollama(modelo: str | None = None) -> None:
    modelo_objetivo = modelo or config.MODELO_LLM
    configurar_timeout_ollama(timeout_lectura=10.0)
    try:
        modelos_resp = ollama.list()
        items = modelos_resp.get("models", []) if isinstance(modelos_resp, dict) else getattr(modelos_resp, "models", [])
        instalados = set()
        for m in items:
            nombre = getattr(m, "model", None) or getattr(m, "name", None)
            if not nombre and isinstance(m, dict):
                nombre = m.get("model") or m.get("name")
            if nombre:
                instalados.add(nombre)
    except Exception as e:
        raise RuntimeError("Ollama no responde. Ábrelo y reintenta.") from e
    coincide = any(
        isinstance(n, str)
        and (
            n == modelo_objetivo
            or (":" not in modelo_objetivo and n == f"{modelo_objetivo}:latest")
        )
        for n in instalados
    )
    if not coincide:
        raise RuntimeError(f"Falta el modelo. Ejecuta: ollama pull {modelo_objetivo}")


def _parsear_args_cli(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=True, prog="jinxas")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Lanza el modo demo visual de portafolio (8s sobre fondo neutro oscuro).",
    )
    parser.add_argument("--frameless", action="store_true", help="Oculta barra de título en modo demo.")
    parser.add_argument("--no-loop", action="store_true", help="Ejecuta la secuencia demo de 8s una sola vez.")
    parser.add_argument("--on-top", action="store_true", help="Mantiene la ventana demo siempre visible.")
    parser.add_argument("--width", type=int, default=600, help="Ancho de ventana en modo demo.")
    parser.add_argument("--height", type=int, default=880, help="Alto de ventana en modo demo.")
    parser.add_argument("--x", type=int, default=None, help="Posición X de ventana en modo demo.")
    parser.add_argument("--y", type=int, default=None, help="Posición Y de ventana en modo demo.")
    parser.add_argument("--delay", type=float, default=0.0, help="Espera previa en segundos antes de iniciar demo.")
    parser.add_argument("--auto-close", type=float, default=None, help="Cierra la ventana demo tras N segundos.")
    return parser.parse_args(argv if argv is not None else sys.argv[1:])


def main(argv: list[str] | None = None) -> None:
    args = _parsear_args_cli(argv)
    if args.demo:
        from jinxas.demo import lanzar_demo_portafolio

        lanzar_demo_portafolio(
            width=args.width,
            height=args.height,
            x=args.x,
            y=args.y,
            frameless=args.frameless,
            loop=not args.no_loop,
            on_top=args.on_top,
            delay_sec=args.delay,
            auto_close_sec=args.auto_close,
        )
        return

    configurar_utf8()
    configurar_logging()
    try:
        verificar_ollama()
    except RuntimeError as exc:
        logging.error("%s", exc)
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    detener.clear()
    evento_reinicio.clear()
    evento_regenerar.clear()

    api_js = ApiPanel(evento_reinicio, evento_regenerar)
    ruta_panel = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "panel.html")
    ventana = panel.crear_ventana(ruta_html=ruta_panel, api=api_js)
    _interfaz_mod.panel = panel

    # Asegurarnos de que el logger raíz envíe datos a la UI antes de iniciar hilos
    handler_ui = WebViewLogHandler(ventana)
    handler_ui.setLevel(logging.INFO)
    logging.getLogger().addHandler(handler_ui)

    # Al cerrar la ventana con la 'X', el hilo de voz también para
    ventana.events.closed += detener.set

    # Precargar modelos Whisper (centinela y comandos) y arrancar el hilo de voz ya con panel enlazado
    threading.Thread(target=precargar_modelos, daemon=True, name="precarga-whisper").start()
    hilo_voz = threading.Thread(
        target=bucle_voz_secundario,
        args=(detener, panel, api_js, evento_reinicio, evento_regenerar),
        daemon=True,
    )
    hilo_voz.start()
    try:
        webview.start()
    finally:
        detener.set()
        cerrar_audio()
        logging.getLogger().removeHandler(handler_ui)


if __name__ == "__main__":
    main()

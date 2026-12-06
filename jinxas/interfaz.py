"""
interfaz.py — Puente Python → Frontend (pywebview)
Fase 6 · JinxAS

Expone ControladorPanel, que traduce llamadas Python a JavaScript
usando ventana.evaluate_js(), y ApiPanel (JS → Python) para control
desde el frontend (Emergency Flush, Regenerar, etc.).
"""
from __future__ import annotations

import json
import logging
import os
import threading

from jinxas import config

class ApiPanel:
    """Clase puente para pywebview (JS → Python) (F6-02, F6-04)."""

    def __init__(self, evento_reinicio=None, evento_regenerar=None):
        self.evento_reinicio = evento_reinicio
        self.evento_regenerar = evento_regenerar
        self._contexto: list | None = None
        self._lock = threading.Lock()

    @property
    def contexto(self) -> list | None:
        with self._lock:
            return self._contexto

    @contexto.setter
    def contexto(self, valor: list | None) -> None:
        with self._lock:
            self._contexto = valor

    def reiniciar_memoria(self) -> bool:
        if self.evento_reinicio:
            self.evento_reinicio.set()
        return True

    def regenerar(self) -> bool:
        if self.evento_regenerar:
            self.evento_regenerar.set()
        return True

    # Métodos para retrocompatibilidad
    def limpiar_memoria_ui(self) -> None:
        try:
            self.reiniciar_memoria()
            logging.info("[ApiPanel] Flush solicitado desde el panel UI (delegado al hilo de voz).")
        except Exception as exc:
            logging.error("[ApiPanel] Error al solicitar limpieza de historial: %s", exc)

    def repetir_audio_ui(self) -> None:
        try:
            self.regenerar()
            logging.info("[ApiPanel] Repetición de audio solicitada desde el panel UI.")
        except Exception as exc:
            logging.error("[ApiPanel] Error al solicitar repetición de audio: %s", exc)


# Alias para retrocompatibilidad
InterfazAPI = ApiPanel


class ControladorPanel:
    """Controlador del panel Jinx (mini-widget).

    Uso:
        panel = ControladorPanel(evento_reinicio, evento_regenerar)
        panel.crear_ventana()
        panel.actualizar_estado(1)
        panel.actualizar_respuesta("Hola mundo", 843)
    """

    def __init__(self, evento_reinicio=None, evento_regenerar=None) -> None:
        self.evento_reinicio = evento_reinicio
        self.evento_regenerar = evento_regenerar
        self._lock = threading.RLock()
        self._ventana = None
        self._ventana_conectada = None
        self.api: ApiPanel | None = None
        self._ultimo_paso = 1
        self._hablando = False
        self._ultima_respuesta = ""
        self._ultima_latencia = 0
        self._ultimos_tiempos: dict = {}
        self._satelites: dict[tuple[int, int], tuple[str | None, str | None]] = {}

    @property
    def ventana(self):
        with self._lock:
            return self._ventana

    @ventana.setter
    def ventana(self, val):
        self.vincular_ventana(val, auto_sincronizar=True)

    def vincular_ventana(self, val, auto_sincronizar: bool = True) -> None:
        """Asocia una ventana pywebview al controlador de forma thread-safe."""
        conectar = False
        with self._lock:
            self._ventana = val
            if (
                auto_sincronizar
                and val is not None
                and val is not self._ventana_conectada
                and hasattr(val, "events")
                and hasattr(val.events, "loaded")
            ):
                conectar = True
        if conectar:
            try:
                val.events.loaded += self.sincronizar
                with self._lock:
                    self._ventana_conectada = val
            except Exception as exc:
                logging.debug("[ControladorPanel] No se pudo enlazar events.loaded: %s", exc)

    def sincronizar(self) -> None:
        """Sincroniza el estado del backend con el frontend al cargar la ventana (F6-06)."""
        with self._lock:
            if not self._ventana:
                return
            hablando = self._hablando
            ultimo_paso = self._ultimo_paso
            ultima_respuesta = self._ultima_respuesta
            ultima_latencia = self._ultima_latencia
            ultimos_tiempos = dict(self._ultimos_tiempos)
            satelites = list(self._satelites.items())
        try:
            self.enviar_configuracion()
            self.actualizar_estado(ultimo_paso)
            if hablando:
                self.set_hablando(True)
            if ultima_respuesta:
                self.actualizar_respuesta(ultima_respuesta, ultima_latencia)
            if ultimos_tiempos:
                self.actualizar_tiempos(ultimos_tiempos)
            for (hub, sat), (titulo, desc) in satelites:
                self.actualizar_satelite(hub, sat, titulo, desc)
            self._eval("if (typeof ajustarLienzo === 'function') { ajustarLienzo(); }")
        except Exception as exc:
            logging.warning("[ControladorPanel] Error en sincronizar arranque: %s", exc)

    def enviar_configuracion(self) -> None:
        """Envía los parámetros reales de configuración al panel UI (F6-01)."""
        if not self.ventana:
            return
        datos = {
            "modelo_llm": config.MODELO_LLM,
            "modelo_whisper": config.MODELO_WHISPER,
            "idioma_whisper": config.IDIOMA_WHISPER,
            "voz_tts": config.VOZ_TTS,
            "temperatura": config.LLM_OPCIONES.get("temperature", 0.3),
            "ciudad": config.CIUDAD,
        }
        self._eval(f"if(window.jinxUI && window.jinxUI.setConfig) {{ window.jinxUI.setConfig({json.dumps(datos)}); }}")

    def crear_ventana(self, ruta_html: str | None = None, api: ApiPanel | None = None) -> object:
        import webview
        if ruta_html is None:
            ruta_html = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "panel.html")
        api_inst = api if api is not None else ApiPanel(self.evento_reinicio, self.evento_regenerar)
        with self._lock:
            self.api = api_inst
        self.ventana = webview.create_window(
            "JinxAS",
            ruta_html,
            width=580,
            height=900,
            min_size=(420, 640),
            js_api=api_inst,
        )
        return self.ventana

    # ──────────────────────────────────────────
    # Métodos públicos (seguros para hilos)
    # ──────────────────────────────────────────

    def actualizar_estado(self, paso: int) -> None:
        """Resalta el hub activo en el pipeline (pasos 1-5).

        Paso 1 → Centinela  (hub-1)
        Paso 2 → Transcripción (hub-2)
        Paso 3 → El Núcleo  (hub-3)
        Paso 4 → Síntesis   (hub-4)
        Paso 5 → Salida generada
        """
        paso_int = int(paso)
        with self._lock:
            self._ultimo_paso = paso_int
            if paso_int != 4:
                self._hablando = False
        self._eval(f"if (window.jinxUI) {{ window.jinxUI.setEstado({paso_int}); }}")

    def set_hablando(self, activo: bool, restaurar: bool = True) -> None:
        """Activa o desactiva la animación de habla en el panel UI."""
        activo_bool = bool(activo)
        with self._lock:
            self._hablando = activo_bool
            ventana = self._ventana
        if not ventana:
            return
        activo_js = "true" if activo_bool else "false"
        restaurar_js = "true" if restaurar else "false"
        self._eval(
            f"if (window.jinxUI && window.jinxUI.setHablando) {{ window.jinxUI.setHablando({activo_js}, {restaurar_js}); }} "
            f"else if (window.jinxUI && {activo_js}) {{ window.jinxUI.setEstado(4); }}"
        )

    def actualizar_respuesta(self, texto: str, latencia: int) -> None:
        """Actualiza el texto de la última respuesta y la latencia en ms."""
        lat_int = int(latencia)
        with self._lock:
            self._ultima_respuesta = texto
            self._ultima_latencia = lat_int
        self._eval(f"if (window.jinxUI && window.jinxUI.setRespuesta) {{ window.jinxUI.setRespuesta({json.dumps(texto)}, {lat_int}); }}")

    def actualizar_tiempos(self, tiempos: dict) -> None:
        """Actualiza las métricas de telemetría de tiempos en el panel UI."""
        copia = dict(tiempos) if isinstance(tiempos, dict) else {}
        with self._lock:
            self._ultimos_tiempos = copia
            ventana = self._ventana
        if not ventana:
            return
        tiempos_seguros = json.dumps(copia)
        try:
            self._eval(f"if(window.jinxUI && window.jinxUI.setTiempos) {{ window.jinxUI.setTiempos({tiempos_seguros}); }}")
        except Exception as e:
            logging.warning("Error al actualizar tiempos en UI: %s", e)

    def actualizar_satelite(self, hub: int, sat: int, titulo: str = None, desc: str = None) -> None:
        """Actualiza dinámicamente el título y descripción de cualquier satélite en el panel."""
        hub_int = int(hub)
        sat_int = int(sat)
        with self._lock:
            self._satelites[(hub_int, sat_int)] = (titulo, desc)
            ventana = self._ventana
        if not ventana:
            return
        t_seguro = json.dumps(titulo) if titulo else "null"
        d_seguro = json.dumps(desc) if desc else "null"
        self._eval(
            f"if(window.jinxUI && window.jinxUI.actualizarSatelite) {{ window.jinxUI.actualizarSatelite({hub_int}, {sat_int}, {t_seguro}, {d_seguro}); }}"
        )

    def actualizar_detalle(self, paso: int, titulo: str, desc: str) -> None:
        """Compatibilidad con satélite principal de cada etapa (satélite 1)."""
        self.actualizar_satelite(paso, 1, titulo, desc)

    # ──────────────────────────────────────────
    # Método interno
    # ──────────────────────────────────────────

    def _eval(self, js: str) -> None:
        """Ejecuta JS en la ventana pywebview de forma segura.

        Si la ventana no está lista o ya fue cerrada, captura la
        excepción y registra un warning en lugar de propagar el error.
        """
        ventana = self.ventana
        if not ventana:
            return
        try:
            ventana.evaluate_js(js)
        except Exception as exc:
            logging.warning("[ControladorPanel] evaluate_js falló: %s", exc)


class WebViewLogHandler(logging.Handler):
    def __init__(self, ventana):
        super().__init__()
        self.ventana = ventana
        self._estado_hilo = threading.local()
        self.setFormatter(logging.Formatter('%(levelname)s - %(message)s'))

    def emit(self, record):
        ventana = self.ventana
        if not ventana or getattr(self._estado_hilo, "emitiendo", False):
            return
        self._estado_hilo.emitiendo = True
        try:
            msg = self.format(record)
            msg_seguro = json.dumps(msg)
            ventana.evaluate_js(f"if(window.jinxUI && window.jinxUI.addLog) {{ window.jinxUI.addLog({msg_seguro}); }}")
        except Exception:
            pass
        finally:
            self._estado_hilo.emitiendo = False


# Instancia o referencia por defecto para resolución de panel
panel: ControladorPanel | None = None



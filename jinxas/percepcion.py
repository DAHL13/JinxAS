import logging
import re
import threading
import time
import numpy as np
import speech_recognition as sr
import whisper
from thefuzz import fuzz
from jinxas import config
from jinxas.config import PALABRA_ACTIVACION
from jinxas.comandos import normalizar


class MicrofonoNoDisponible(RuntimeError):
    """Se lanza cuando el hardware de micrófono no es accesible (OSError de PyAudio)."""

_LOCK_MODELOS = threading.Lock()
_MODELO_CENTINELA = None
_CALIBRACIONES_RECONOCEDOR: dict[int, float] = {}
INTERVALO_CALIBRACION_SEG = 300.0

# ── Caché perezosa para STT de comandos (independiente del centinela) ──────────
_RECONOCEDOR_COMANDOS = None
_MODELO_WHISPER_COMANDOS = None
_MODELOS_EXTRA: dict[str, object] = {}

# Reconocedor compartido del centinela (se mantiene para no romper la lógica interna)
_RECOGNIZER = sr.Recognizer()
_RECOGNIZER.energy_threshold = 300
_RECOGNIZER.dynamic_energy_threshold = True
_RECOGNIZER.dynamic_energy_adjustment_damping = 0.15
_RECOGNIZER.pause_threshold = 0.8


def _obtener_reconocedor_comandos() -> sr.Recognizer:
    """Devuelve el reconocedor dedicado a comandos, creándolo la primera vez."""
    global _RECONOCEDOR_COMANDOS
    if _RECONOCEDOR_COMANDOS is None:
        _RECONOCEDOR_COMANDOS = sr.Recognizer()
        _RECONOCEDOR_COMANDOS.energy_threshold = 300
        _RECONOCEDOR_COMANDOS.dynamic_energy_threshold = True
        _RECONOCEDOR_COMANDOS.pause_threshold = 0.8
    return _RECONOCEDOR_COMANDOS


def _obtener_modelo_centinela():
    """Carga el modelo centinela de Whisper de forma segura con lock (doble comprobación)."""
    global _MODELO_CENTINELA
    if _MODELO_CENTINELA is None:
        with _LOCK_MODELOS:
            if _MODELO_CENTINELA is None:
                logging.info("Cargando modelo centinela de Whisper (%s)...", config.MODELO_WAKEWORD)
                _MODELO_CENTINELA = whisper.load_model(config.MODELO_WAKEWORD)
    return _MODELO_CENTINELA


def _obtener_modelo_comandos(nombre_modelo: str | None = None):
    """Carga el modelo Whisper principal para comandos de forma segura con lock."""
    global _MODELO_WHISPER_COMANDOS
    objetivo = nombre_modelo or config.MODELO_WHISPER
    if objetivo == config.MODELO_WHISPER:
        if _MODELO_WHISPER_COMANDOS is None:
            with _LOCK_MODELOS:
                if _MODELO_WHISPER_COMANDOS is None:
                    logging.info("Cargando modelo Whisper principal (comandos)...")
                    _MODELO_WHISPER_COMANDOS = whisper.load_model(config.MODELO_WHISPER)
        return _MODELO_WHISPER_COMANDOS

    if objetivo not in _MODELOS_EXTRA:
        with _LOCK_MODELOS:
            if objetivo not in _MODELOS_EXTRA:
                logging.info("Cargando modelo Whisper (%s)...", objetivo)
                _MODELOS_EXTRA[objetivo] = whisper.load_model(objetivo)
    return _MODELOS_EXTRA[objetivo]


def precargar_modelos() -> None:
    """
    Precarga en memoria los modelos Whisper (centinela y comandos) de forma thread-safe.
    Evita latencias prolongadas durante el primer comando del usuario.
    """
    _obtener_modelo_centinela()
    _obtener_modelo_comandos()


# ── Filtro de alucinaciones ────────────────────────────────────────────────────
ALUCINACIONES = ("amara.org", "subtitulos", "gracias por ver", "suscribete")


# Alias para retrocompatibilidad interna
_normalizar_simple = normalizar


def filtrar_transcripcion(res: dict) -> str | None:
    """
    Descarta transcripciones vacías, alucinadas o con baja probabilidad de habla real.
    Retorna el texto limpio o None si debe ignorarse.
    """
    texto = (res.get("text") or "").strip()
    if len(texto) < 2:
        return None

    segs = res.get("segments") or []
    if not segs:
        return None

    # Todos los segmentos sin habla detectada → descartar
    if all(s.get("no_speech_prob", 0.0) > 0.6 for s in segs):
        return None

    # Logprob promedio muy bajo → transcripción de ruido
    avg_logprob = sum(s.get("avg_logprob", 0.0) for s in segs) / len(segs)
    if avg_logprob < -1.0:
        return None

    # Cadenas propias de subtítulos de YouTube u otros artefactos
    texto_norm = _normalizar_simple(texto)
    if any(a in texto_norm for a in ALUCINACIONES):
        return None

    return texto

def _tokens_wakeword(texto: str) -> list[str]:
    """Limpia puntuación y devuelve tokens en minúsculas de 3 o más caracteres."""
    limpio = re.sub(r"[^\w\s]", "", (texto or "").lower())
    return [p for p in limpio.split() if len(p) >= 3]


def coincide_wakeword(texto: str, variantes: list, umbral: int | None = None) -> bool:
    # Compara cada palabra de 3 o más letras del texto transcrito contra las variantes aceptadas
    if umbral is None:
        umbral = getattr(config, "UMBRAL_WAKEWORD", 90)
    palabras = _tokens_wakeword(texto)
    return any(fuzz.ratio(p, v.lower()) >= umbral for p in palabras for v in variantes)


def mejor_similitud_wakeword(texto: str, variantes: list) -> tuple[str, float]:
    """Devuelve (palabra, similitud) de la palabra de >=3 letras más parecida a una variante."""
    palabras = _tokens_wakeword(texto)
    if not palabras or not variantes:
        return ("", 0.0)
    mejor_palabra = ""
    mejor_score = 0.0
    for p in palabras:
        for v in variantes:
            score = float(fuzz.ratio(p, v.lower()))
            if score > mejor_score:
                mejor_score = score
                mejor_palabra = p
    return (mejor_palabra, mejor_score)

def _asegurar_calibracion(recognizer, source, panel) -> None:
    """Calibra el ruido ambiental solo al inicio o tras INTERVALO_CALIBRACION_SEG."""
    ahora = time.monotonic()
    ultima_cal = _CALIBRACIONES_RECONOCEDOR.get(id(recognizer), 0.0)
    if ultima_cal == 0.0 or (ahora - ultima_cal) >= INTERVALO_CALIBRACION_SEG:
        logging.info("Calibrando ruido ambiental para modo centinela...")
        if panel:
            panel.actualizar_satelite(1, 1, "Centinela", "Calibrando ruido...")
        recognizer.adjust_for_ambient_noise(source, duration=1)
        _CALIBRACIONES_RECONOCEDOR[id(recognizer)] = time.monotonic()
        umbral = getattr(recognizer, "energy_threshold", None)
        if isinstance(umbral, (int, float)) and umbral > 0:
            _obtener_reconocedor_comandos().energy_threshold = float(umbral)


def _evaluar_rafaga_centinela(audio, modelo_centinela, variantes: list, panel) -> bool:
    """Transcribe una ráfaga de audio del centinela y verifica si coincide con el wake word."""
    raw_data = audio.get_raw_data(convert_rate=16000, convert_width=2)
    if not raw_data:
        return False
    audio_np = np.frombuffer(raw_data, dtype=np.int16).astype(np.float32) / 32768.0
    if audio_np.size == 0:
        return False

    resultado = modelo_centinela.transcribe(audio_np, language="en", fp16=False)
    texto_detectado = resultado.get("text", "").strip()
    if not texto_detectado:
        return False

    texto_limpio = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", texto_detectado.lower())).strip()
    if coincide_wakeword(texto_limpio, variantes):
        logging.info("¡Palabra de activación detectada con éxito!")
        logging.debug("Palabra de activación detectada: '%s'", texto_detectado)
        if panel:
            panel.actualizar_satelite(1, 1, "Micrófono", "Detectado: ¡Jinx!")
        return True

    palabra_casi, score_casi = mejor_similitud_wakeword(texto_limpio, variantes)
    if score_casi >= 70:
        logging.debug("Casi-coincidencia wake word: '%s' -> %.1f", palabra_casi, score_casi)
    return False


def esperar_palabra_activacion(
    palabra_clave: str = PALABRA_ACTIVACION,
    variaciones: list = None,
    evento_apagar=None,
    panel=None,
    eventos_interrupcion: tuple = (),
) -> bool:
    """
    Modo Centinela: Escucha pasivamente en segundo plano con Whisper (modelo tiny.en)
    hasta detectar la palabra clave de activación 'Jinx' o sus variantes fonéticas.
    """
    def _interrumpido() -> bool:
        if evento_apagar and evento_apagar.is_set():
            return True
        return any(e is not None and e.is_set() for e in eventos_interrupcion)

    modelo_centinela = _obtener_modelo_centinela()
    recognizer = _RECOGNIZER

    variantes = list(config.VARIANTES_WAKEWORD)
    if variaciones:
        variantes.extend(variaciones)
    if palabra_clave and palabra_clave.lower() not in variantes:
        variantes.append(palabra_clave.lower())

    try:
        with sr.Microphone() as source:
            _asegurar_calibracion(recognizer, source, panel)
            logging.info("Centinela activo. Esperando palabra de activación...")
            if panel:
                panel.actualizar_satelite(1, 1, "Centinela Activo", "Esperando 'Jinx'...")
                umbral_ui = getattr(recognizer, "energy_threshold", 300)
                if isinstance(umbral_ui, (int, float)):
                    panel.actualizar_satelite(1, 2, "Umbral Energía", f"{umbral_ui:.2f} SNR")

            while not _interrumpido():
                try:
                    audio = recognizer.listen(source, timeout=1, phrase_time_limit=3)
                except sr.WaitTimeoutError:
                    continue
                if _interrumpido():
                    return False
                try:
                    if _evaluar_rafaga_centinela(audio, modelo_centinela, variantes, panel):
                        return True
                except Exception as e:
                    logging.debug("Ráfaga de audio no procesada o descartada: %s", e)

            return False

    except KeyboardInterrupt:
        logging.info("Espera de palabra de activación interrumpida.")
        return False
    except OSError as e:
        raise MicrofonoNoDisponible(str(e)) from e
    except Exception as e:
        logging.error("Error inesperado en centinela de activación: %s", e)
        return False

def limpiar_texto_transcrito(texto: str) -> str:
    """
    Limpia el texto transcrito eliminando espacios duplicados,
    caracteres no imprimibles y signos extraños al inicio/final.
    """
    if not texto:
        return ""

    # Eliminar caracteres de control no imprimibles
    texto = "".join(ch for ch in texto if ch.isprintable())

    # Normalizar espacios en blanco múltiples a uno solo
    texto = re.sub(r"\s+", " ", texto).strip()

    # Eliminar signos de puntuación o caracteres extraños al inicio o final
    texto = re.sub(r"^[\s\-_~`\"'«»“”„*#]+|[\s\-_~`\"'«»“”„*#]+$", "", texto)

    return texto.strip()

def escuchar_y_transcribir(
    modelo: str | None = None,
    tiempo_maximo: int | None = None,
    phrase_time_limit: int | None = None,
    initial_prompt: str = "",
    evento_apagar=None,
    panel=None,
) -> str | None:
    """
    Captura un comando de voz y lo transcribe con Whisper.

    - Usa el reconocedor y el modelo cacheados para comandos (independiente del centinela).
    - NO llama a adjust_for_ambient_noise para no perder el primer segundo de audio.
    - Propaga MicrofonoNoDisponible si el hardware falla.
    - Aplica filtrar_transcripcion() para descartar alucinaciones.
    """
    if evento_apagar and evento_apagar.is_set():
        return None

    tiempo_maximo = config.TIEMPO_MAXIMO_ESCUCHA if tiempo_maximo is None else tiempo_maximo
    phrase_time_limit = config.PHRASE_TIME_LIMIT if phrase_time_limit is None else phrase_time_limit

    r = _obtener_reconocedor_comandos()
    if modelo is not None and not isinstance(modelo, str):
        modelo_whisper = modelo
        nombre_modelo_ui = config.MODELO_WHISPER
    else:
        nombre_modelo_ui = modelo or config.MODELO_WHISPER
        modelo_whisper = _obtener_modelo_comandos(nombre_modelo_ui)

    # ── Captura de audio ──────────────────────────────────────────────────────
    try:
        with sr.Microphone() as fuente:
            logging.info("Escuchando comando... (máximo %s s)", phrase_time_limit)
            if panel:
                panel.actualizar_satelite(2, 1, "Micrófono", f"Escuchando ({phrase_time_limit}s)...")
                panel.actualizar_satelite(2, 2, "Modelo Whisper", f"{nombre_modelo_ui} (en caché)")
            try:
                audio = r.listen(
                    fuente,
                    timeout=tiempo_maximo,
                    phrase_time_limit=phrase_time_limit,
                )
                logging.info("Audio capturado. Transcribiendo...")
            except sr.WaitTimeoutError:
                logging.info("Tiempo de espera agotado: no se detectó voz.")
                return None
    except OSError as e:
        raise MicrofonoNoDisponible(str(e)) from e

    if evento_apagar and evento_apagar.is_set():
        return None

    # ── Transcripción numpy directa ───────────────────────────────────────────
    try:
        crudo = audio.get_raw_data(convert_rate=16000, convert_width=2)
        audio_np = np.frombuffer(crudo, dtype=np.int16).astype(np.float32) / 32768.0

        if panel:
            panel.actualizar_satelite(2, 1, "Whisper", "Transcribiendo...")

        res = modelo_whisper.transcribe(
            audio_np,
            language=config.IDIOMA_WHISPER,
            fp16=False,
            initial_prompt=initial_prompt,
            condition_on_previous_text=False,
        )

        texto = filtrar_transcripcion(res)
        if texto:
            texto = limpiar_texto_transcrito(texto)
            logging.info("Texto reconocido (%d caracteres).", len(texto))
            logging.debug('Texto reconocido: "%s"', texto)
        else:
            logging.info("Transcripción descartada por filtro de alucinaciones.")
        return texto or None

    except Exception as e:
        logging.error("Error durante la transcripción: %s", e)
        return None

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")
    escuchar_y_transcribir()

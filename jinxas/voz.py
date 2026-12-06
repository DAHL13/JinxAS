import asyncio
import contextlib
import hashlib
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import edge_tts
from jinxas import config
from jinxas.config import VOZ_TTS

_ASYNCIO_RUN_ORIGINAL = asyncio.run
_LOCK_AUDIO = threading.RLock()
_LOCK_HOOK_HABLA = threading.Lock()
_ON_HABLA_INICIO = None
_ON_HABLA_FIN = None
_EVENTO_DETENER_GLOBAL: threading.Event | None = None

_FRASES_CACHEABLES = {
    "dime",
    "memoria reiniciada.",
    "hasta luego.",
    "memoria borrada. ¿de qué hablamos ahora?",
}


def establecer_callbacks_habla(on_inicio=None, on_fin=None) -> None:
    """Registra callbacks globales invocados al iniciar y terminar la reproducción de audio."""
    global _ON_HABLA_INICIO, _ON_HABLA_FIN
    with _LOCK_HOOK_HABLA:
        _ON_HABLA_INICIO = on_inicio
        _ON_HABLA_FIN = on_fin


def establecer_evento_detener(evento: threading.Event | None) -> None:
    """Registra un evento global para interrumpir la reproducción de audio inmediatamente."""
    global _EVENTO_DETENER_GLOBAL
    with _LOCK_HOOK_HABLA:
        _EVENTO_DETENER_GLOBAL = evento


def _esta_detenido(evento_detener: threading.Event | None) -> bool:
    if evento_detener is not None and evento_detener.is_set():
        return True
    with _LOCK_HOOK_HABLA:
        ev = _EVENTO_DETENER_GLOBAL
    return bool(ev is not None and ev.is_set())


def cerrar_audio() -> None:
    """Detiene y libera pygame.mixer de forma segura al cerrar la aplicación."""
    with _LOCK_AUDIO:
        try:
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
                pygame.mixer.quit()
        except Exception as exc:
            logging.debug("No se pudo cerrar pygame.mixer limpiamente: %s", exc)


def _ruta_cache_frase(texto: str, voz: str) -> str | None:
    """Devuelve la ruta de caché persistente si el texto es una frase fija cacheable."""
    if texto.strip().lower() not in _FRASES_CACHEABLES:
        return None
    base_cache = getattr(config, "RUTA_CACHE", "")
    if not base_cache:
        return None
    clave = hashlib.sha1(f"{voz}|{texto}".encode(), usedforsecurity=False).hexdigest()[:16]
    return os.path.join(base_cache, "tts_frases", f"{clave}.mp3")


def _disparar_callback_habla(es_inicio: bool) -> None:
    with _LOCK_HOOK_HABLA:
        cb = _ON_HABLA_INICIO if es_inicio else _ON_HABLA_FIN
    if callable(cb):
        try:
            cb()
        except Exception as exc:
            logging.debug("Callback de habla falló: %s", exc)

_MD_LINK = re.compile(r"\[([^\]]+)\]\(https?://[^)\s]+\)")
_URL = re.compile(r"https?://\S+")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
_MD = re.compile(r"[*_`#>]+")


def limpiar_para_tts(texto: str) -> str:
    """Elimina URLs, enlaces Markdown, emojis y marcas para una pronunciación limpia en TTS."""
    if not texto:
        return ""
    texto = _MD_LINK.sub(r"\1", texto)
    texto = _URL.sub("", texto)
    texto = _EMOJI.sub("", texto)
    texto = _MD.sub("", texto)
    return re.sub(r"\s+", " ", texto).strip()


os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = '1'
import pygame  # noqa: E402

async def _generar_audio_edge(texto: str, voz: str, archivo: str):
    comunicador = edge_tts.Communicate(texto, voz)
    await comunicador.save(archivo)


def _generar_audio_sapi_windows(texto: str, archivo_wav: str) -> bool:
    """Genera audio WAV local usando Windows SAPI5 (System.Speech) como respaldo offline."""
    if sys.platform != "win32" or not texto:
        return False

    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$voz = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'es*' } | Select-Object -First 1; "
        "if ($voz) { $s.SelectVoice($voz.VoiceInfo.Name) }; "
        "$s.SetOutputToWaveFile($env:JINX_TTS_SALIDA); "
        "$s.Speak($env:JINX_TTS_TEXTO); "
        "$s.Dispose()"
    )
    env = os.environ.copy()
    env["JINX_TTS_TEXTO"] = texto
    env["JINX_TTS_SALIDA"] = archivo_wav

    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode == 0 and os.path.isfile(archivo_wav) and os.path.getsize(archivo_wav) > 0
    except Exception as e:
        logging.warning("Respaldo local SAPI5 falló: %s", e)
        return False


def _crear_archivo_temporal(sufijo: str) -> str:
    """Crea un archivo temporal único de forma exclusiva y devuelve su ruta."""
    with tempfile.NamedTemporaryFile(suffix=sufijo, delete=False) as tmp:
        return tmp.name


def _eliminar_archivos_seguros(*rutas: str | None) -> None:
    """Elimina archivos temporales si existen sin propagar excepciones."""
    for ruta in rutas:
        if ruta and os.path.exists(ruta):
            try:
                os.remove(ruta)
            except Exception as exc:
                logging.debug("No se pudo eliminar el archivo TTS temporal '%s': %s", ruta, exc)


def _emitir_beep_windows() -> None:
    if sys.platform != "win32":
        return
    try:
        import winsound
        winsound.MessageBeep()
    except Exception as exc:
        logging.debug("No se pudo emitir beep de respaldo: %s", exc)


def _guardar_en_cache_tts(origen: str, ruta_cache: str) -> None:
    if not (os.path.isfile(origen) and os.path.getsize(origen) > 0):
        return
    try:
        os.makedirs(os.path.dirname(ruta_cache), exist_ok=True)
        tmp_cache = ruta_cache + ".tmp"
        shutil.copyfile(origen, tmp_cache)
        os.replace(tmp_cache, ruta_cache)
    except Exception as exc:
        logging.debug("No se pudo guardar clip TTS en caché: %s", exc)


def _sintetizar_audio(
    texto: str,
    voz: str,
    runner=None,
    evento_detener: threading.Event | None = None,
    etiqueta_log: str = "",
) -> str | None:
    """Sintetiza texto con Edge-TTS (2 intentos) y respaldo SAPI5; devuelve ruta temporal o None."""
    ruta_mp3 = _crear_archivo_temporal(".mp3")
    for intento in range(2):
        if _esta_detenido(evento_detener):
            _eliminar_archivos_seguros(ruta_mp3)
            return None
        try:
            coro = asyncio.wait_for(_generar_audio_edge(texto, voz, ruta_mp3), timeout=8)
            if runner is not None:
                runner.run(coro)
            else:
                asyncio.run(coro)
            return ruta_mp3
        except Exception as e:
            logging.warning("%sTTS intento %d falló: %s", etiqueta_log, intento + 1, e)

    if _esta_detenido(evento_detener):
        _eliminar_archivos_seguros(ruta_mp3)
        return None

    ruta_wav = _crear_archivo_temporal(".wav")
    if _generar_audio_sapi_windows(texto, ruta_wav):
        logging.info("%sUsando voz local de respaldo (Windows SAPI5).", etiqueta_log)
        _eliminar_archivos_seguros(ruta_mp3)
        return ruta_wav

    _eliminar_archivos_seguros(ruta_mp3, ruta_wav)
    return None


def _reproducir_clip(
    ruta: str,
    on_start: callable = None,
    evento_detener: threading.Event | None = None,
    notificar_habla: bool = True,
) -> bool:
    """Reproduce un archivo de audio bajo _LOCK_AUDIO. Devuelve True si se interrumpió."""
    interrumpido = False
    with _LOCK_AUDIO:
        if _esta_detenido(evento_detener):
            return True
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        pygame.mixer.music.load(ruta)
        if callable(on_start):
            on_start()
        if notificar_habla:
            _disparar_callback_habla(True)
        try:
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                if _esta_detenido(evento_detener):
                    pygame.mixer.music.stop()
                    interrumpido = True
                    break
                time.sleep(0.05)
            pygame.mixer.music.unload()
        finally:
            try:
                pygame.mixer.music.unload()
            except Exception as exc:
                logging.debug("Error al descargar pista de audio: %s", exc)
            if notificar_habla:
                _disparar_callback_habla(False)
    return interrumpido


def reproducir_voz(
    texto: str,
    voz: str | None = None,
    on_start: callable = None,
    evento_detener: threading.Event | None = None,
):
    """
    Genera audio a partir de texto usando edge-tts (con respaldo local Windows SAPI5)
    y lo reproduce con pygame.mixer de forma bloqueante e interrumpible.
    Usa caché persistente para frases cortas fijas del sistema (p. ej. "Dime").
    """
    texto = limpiar_para_tts(texto)
    if not texto or _esta_detenido(evento_detener):
        return

    voz_activa = voz or getattr(config, "VOZ_TTS", VOZ_TTS)
    ruta_cache = _ruta_cache_frase(texto, voz_activa)
    desde_cache = bool(ruta_cache and os.path.isfile(ruta_cache) and os.path.getsize(ruta_cache) > 0)
    archivo_generado = None

    try:
        if desde_cache:
            archivo_reproducir = ruta_cache
        else:
            archivo_generado = _sintetizar_audio(texto, voz_activa, evento_detener=evento_detener)
            if not archivo_generado:
                if not _esta_detenido(evento_detener):
                    _emitir_beep_windows()
                return
            if ruta_cache and archivo_generado.endswith(".mp3"):
                _guardar_en_cache_tts(archivo_generado, ruta_cache)
            archivo_reproducir = archivo_generado

        _reproducir_clip(archivo_reproducir, on_start=on_start, evento_detener=evento_detener, notificar_habla=True)
    except Exception as e:
        logging.error("Error en módulo de voz TTS: %s", e)
    finally:
        with _LOCK_AUDIO, contextlib.suppress(Exception):
            pygame.mixer.music.unload()
        _eliminar_archivos_seguros(archivo_generado)


# ---------------------------------------------------------------------------
# F2-02: Streaming TTS por frases
# ---------------------------------------------------------------------------

# Detecta el final de una frase: cualquier contenido terminado en . ! ? … seguido de espacio
FIN_DE_FRASE = re.compile(r"(.+?[.!?…])\s")
_PATRON_FIN_SIGNO = re.compile(r"[.!?…]\s")
_PATRON_ITEM_LISTA = re.compile(r"(?:^|\n)\s*\d+\.$")
_ABREVIATURAS_NO_CORTE = {
    "dr.", "dra.", "sr.", "sra.", "srta.", "prof.", "ing.", "lic.",
    "etc.", "ej.", "p.", "num.", "núm.", "art.", "vs.", "aprox.",
    "tel.", "av.", "st.", "mr.", "mrs.", "ms.",
}


def _encontrar_corte_frase(buf: str) -> tuple[int, int] | None:
    """Devuelve (fin_frase, fin_separador) ignorando abreviaturas comunes e ítems numerados."""
    for m in _PATRON_FIN_SIGNO.finditer(buf):
        fin_frase = m.start() + 1
        candidato = buf[:fin_frase]
        if buf[m.start()] == ".":
            ultimo_token = candidato.rsplit(None, 1)[-1].lstrip("([{\"'«¿¡").lower()
            if ultimo_token in _ABREVIATURAS_NO_CORTE or _PATRON_ITEM_LISTA.search(candidato.strip()):
                continue
        return fin_frase, m.end()
    return None


def extraer_frases(flujo_texto):
    """
    Generador que consume un iterable de fragmentos de texto (strings o chunks
    de Ollama) y emite frases completas una a una.

    Algoritmo:
      - Acumula fragmentos en un buffer.
      - Emite (yield) cada frase completa válida (evitando cortar en abreviaturas
        comunes o numeraciones de lista) y consume el prefijo del buffer.
      - Al agotar el iterable, emite el remanente si no está vacío.

    Parámetros
    ----------
    flujo_texto : iterable de str
        Puede ser una lista, generador o respuesta chunk-by-chunk de Ollama.

    Yields
    ------
    str
        Una frase completa por cada yield.
    """
    buf = ""
    for fragmento in flujo_texto:
        # Soporta chunks de Ollama (dict con 'message'.content) y strings puros
        if isinstance(fragmento, dict):
            fragmento = (fragmento.get("message") or {}).get("content", "")
        buf += fragmento
        # Emitir todas las frases completas que haya en el buffer
        while True:
            corte = _encontrar_corte_frase(buf)
            if not corte:
                break
            fin_frase, fin_sep = corte
            frase = buf[:fin_frase].strip()
            if frase:
                yield frase
            buf = buf[fin_sep:]
    # Emitir el remanente final (frase sin punto al final)
    resto = buf.strip()
    if resto:
        yield resto


def _vaciar_cola_temporales(cola: queue.Queue) -> None:
    while True:
        try:
            pendiente = cola.get_nowait()
        except queue.Empty:
            break
        _eliminar_archivos_seguros(pendiente)


def _encolar_audio_seguro(
    cola: queue.Queue,
    ruta_audio: str,
    detenido_fn,
) -> bool:
    while not detenido_fn():
        try:
            cola.put(ruta_audio, timeout=0.1)
            return True
        except queue.Full:
            continue
    _eliminar_archivos_seguros(ruta_audio)
    return False


def _producir_frases_streaming(
    frases_iter,
    voz_activa: str,
    cola: queue.Queue,
    cancelar_prod: threading.Event,
    evento_detener: threading.Event | None,
) -> None:
    """Worker productor del pipeline streaming: sintetiza frases y las encola."""
    def _detenido_local() -> bool:
        return cancelar_prod.is_set() or _esta_detenido(evento_detener)

    beep_emitido = False
    usar_runner = asyncio.run is _ASYNCIO_RUN_ORIGINAL
    runner = asyncio.Runner() if usar_runner else None
    try:
        if runner is not None:
            runner.__enter__()
        for frase in frases_iter:
            if _detenido_local():
                break
            frase_limpia = limpiar_para_tts(frase)
            if not frase_limpia:
                continue
            ruta_audio = _sintetizar_audio(
                frase_limpia,
                voz_activa,
                runner=runner,
                evento_detener=evento_detener,
                etiqueta_log="[STR] ",
            )
            if ruta_audio:
                if not _encolar_audio_seguro(cola, ruta_audio, _detenido_local):
                    break
            elif not beep_emitido and not _detenido_local():
                beep_emitido = True
                _emitir_beep_windows()
    except Exception as e:
        logging.error("[STR] Error en hilo productor de TTS: %s", e)
    finally:
        if runner is not None:
            try:
                runner.__exit__(None, None, None)
            except Exception as exc:
                logging.debug("[STR] Error cerrando asyncio.Runner: %s", exc)
        with contextlib.suppress(queue.Full):
            cola.put(None, timeout=0.5)


def reproducir_frases_streaming(
    frases_iter,
    voz: str | None = None,
    on_start: callable = None,
    evento_detener: threading.Event | None = None,
) -> None:
    """
    Reproduce un iterable de frases de texto con TTS pipeline streaming:
    un hilo productor sintetiza cada frase en paralelo mientras el hilo actual
    (consumidor) reproduce los archivos en orden con soporte de cancelación.
    """
    voz_activa = voz or getattr(config, "VOZ_TTS", VOZ_TTS)
    cola: queue.Queue = queue.Queue(maxsize=4)
    cancelar_prod = threading.Event()

    hilo = threading.Thread(
        target=_producir_frases_streaming,
        args=(frases_iter, voz_activa, cola, cancelar_prod, evento_detener),
        daemon=True,
        name="tts-streaming-producer",
    )
    hilo.start()

    estado_habla = {"primer": True, "notificado": False}

    def _inicio_primer_audio():
        if estado_habla["primer"]:
            if callable(on_start):
                on_start()
            _disparar_callback_habla(True)
            estado_habla["notificado"] = True
            estado_habla["primer"] = False

    try:
        while True:
            ruta = cola.get()
            if ruta is None:
                break
            if _esta_detenido(evento_detener):
                cancelar_prod.set()
                _eliminar_archivos_seguros(ruta)
                break
            try:
                interrumpido = _reproducir_clip(
                    ruta,
                    on_start=_inicio_primer_audio,
                    evento_detener=evento_detener,
                    notificar_habla=False,
                )
                if interrumpido:
                    cancelar_prod.set()
                    break
            except Exception as e:
                logging.error("[STR] Error reproduciendo frase: %s", e)
            finally:
                _eliminar_archivos_seguros(ruta)
    finally:
        cancelar_prod.set()
        _vaciar_cola_temporales(cola)
        if estado_habla["notificado"]:
            _disparar_callback_habla(False)

    hilo.join(timeout=2)


if __name__ == "__main__":

    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")
    mensaje_prueba = "¡Hola! Soy Jinx, tu asistente de voz local. El módulo de voz está listo."
    logging.info("Módulo de síntesis de voz (TTS) - Jinx")
    logging.info('Generando y reproduciendo: "%s"', mensaje_prueba)
    reproducir_voz(mensaje_prueba)
    logging.info("Reproducción finalizada.")

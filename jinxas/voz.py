import asyncio
import logging
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import edge_tts
from jinxas.config import VOZ_TTS

_LOCK_AUDIO = threading.RLock()
_LOCK_HOOK_HABLA = threading.Lock()
_ON_HABLA_INICIO = None
_ON_HABLA_FIN = None


def establecer_callbacks_habla(on_inicio=None, on_fin=None) -> None:
    """Registra callbacks globales invocados al iniciar y terminar la reproducción de audio."""
    global _ON_HABLA_INICIO, _ON_HABLA_FIN
    with _LOCK_HOOK_HABLA:
        _ON_HABLA_INICIO = on_inicio
        _ON_HABLA_FIN = on_fin


def _disparar_callback_habla(es_inicio: bool) -> None:
    with _LOCK_HOOK_HABLA:
        cb = _ON_HABLA_INICIO if es_inicio else _ON_HABLA_FIN
    if callable(cb):
        try:
            cb()
        except Exception as exc:
            logging.debug("Callback de habla falló: %s", exc)

_URL = re.compile(r"https?://\S+")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_MD = re.compile(r"[*_`#>]+")


def limpiar_para_tts(texto: str) -> str:
    """Elimina URLs, emojis y markdown para asegurar una pronunciación limpia en TTS."""
    if not texto:
        return ""
    texto = _URL.sub("", texto)
    texto = _EMOJI.sub("", texto)
    texto = _MD.sub("", texto)
    return re.sub(r"\s+", " ", texto).strip()


os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = '1'
import pygame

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
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode == 0 and os.path.isfile(archivo_wav) and os.path.getsize(archivo_wav) > 0
    except Exception as e:
        logging.warning("Respaldo local SAPI5 falló: %s", e)
        return False


def reproducir_voz(texto: str, voz: str = VOZ_TTS, on_start: callable = None):
    """
    Genera audio a partir de texto usando edge-tts (con respaldo local Windows SAPI5)
    y lo reproduce con pygame.mixer de forma bloqueante.
    Usa un archivo temporal dinámico por invocación para evitar colisiones y limpiar el sistema correctamente.

    Parámetros
    ----------
    texto : str
        Texto a sintetizar y reproducir.
    voz : str
        Voz de edge-tts a usar (por defecto la de config.VOZ_TTS).
    on_start : callable, opcional
        Callback invocado justo antes de que pygame inicie la reproducción.
        Úsalo para registrar el timestamp de primer audio (TTFA).
    """
    texto = limpiar_para_tts(texto)
    if not texto:
        return

    # Crear un archivo temporal único para esta reproducción
    tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
    archivo_temporal = tmp.name
    tmp.close()  # Cerrar antes de que edge-tts escriba en él
    archivo_wav = archivo_temporal[:-4] + ".wav"
    archivo_reproducir = archivo_temporal

    try:
        # Generar archivo de audio con edge-tts con reintentos y timeout de red
        for intento in range(2):
            try:
                asyncio.run(asyncio.wait_for(_generar_audio_edge(texto, voz, archivo_temporal), timeout=8))
                break
            except Exception as e:
                logging.warning("TTS intento %d falló: %s", intento + 1, e)
        else:
            if _generar_audio_sapi_windows(texto, archivo_wav):
                logging.info("Usando voz local de respaldo (Windows SAPI5).")
                archivo_reproducir = archivo_wav
            else:
                if sys.platform == "win32":
                    import winsound
                    winsound.MessageBeep()
                return

        with _LOCK_AUDIO:
            # Inicializar mixer si no está activo
            if not pygame.mixer.get_init():
                pygame.mixer.init()

            # Cargar y reproducir el archivo de audio
            pygame.mixer.music.load(archivo_reproducir)
            # Invocar el callback de inicio justo antes del primer sample de audio
            if callable(on_start):
                on_start()
            _disparar_callback_habla(True)
            try:
                pygame.mixer.music.play()

                # Bucle de espera activo que bloquea el hilo hasta terminar la reproducción
                while pygame.mixer.music.get_busy():
                    time.sleep(0.1)

                # Descargar y liberar el archivo de audio
                pygame.mixer.music.unload()
            finally:
                _disparar_callback_habla(False)

    except Exception as e:
        logging.error("Error en módulo de voz TTS: %s", e)
    finally:
        with _LOCK_AUDIO:
            try:
                pygame.mixer.music.unload()
            except Exception:
                pass
        # Eliminar archivos temporales dinámicos del sistema
        for ruta_tmp in (archivo_temporal, archivo_wav):
            if os.path.exists(ruta_tmp):
                try:
                    os.remove(ruta_tmp)
                except Exception as e:
                    logging.error("No se pudo eliminar el archivo TTS temporal: %s", e)


# ---------------------------------------------------------------------------
# F2-02: Streaming TTS por frases
# ---------------------------------------------------------------------------

# Detecta el final de una frase: cualquier contenido terminado en . ! ? … seguido de espacio
FIN_DE_FRASE = re.compile(r"(.+?[.!?…])\s")
_PATRON_FIN_SIGNO = re.compile(r"[.!?…]\s")
_PATRON_ITEM_LISTA = re.compile(r"^\d+\.$")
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
            ultimo_token = candidato.rsplit(None, 1)[-1].lower()
            if ultimo_token in _ABREVIATURAS_NO_CORTE or _PATRON_ITEM_LISTA.match(candidato.strip()):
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


def reproducir_frases_streaming(
    frases_iter,
    voz: str = VOZ_TTS,
    on_start: callable = None,
) -> None:
    """
    Reproduce un iterable de frases de texto con TTS pipeline streaming:
    un hilo productor sintetiza cada frase a .mp3 en paralelo mientras
    el hilo actual (consumidor) reproduce los archivos en orden.

    Arquitectura:
      - Cola bounded  : queue.Queue(maxsize=4) — back-pressure natural.
      - Productor     : hilo daemon que sintetiza y encola rutas de .mp3.
      - Consumidor    : hilo actual que desencola y reproduce con pygame.
      - Centinela     : None al final de la cola indica fin de producción.
      - on_start      : callback disparado justo antes del PRIMER play().
      - Limpieza      : cada .mp3 se elimina inmediatamente tras reproducirlo.

    Parámetros
    ----------
    frases_iter : iterable de str
        Frases ya segmentadas (salida de extraer_frases() o lista manual).
    voz : str
        Voz de edge-tts.
    on_start : callable, opcional
        Se invoca exactamente una vez, antes del primer pygame.play().
    """
    cola: queue.Queue = queue.Queue(maxsize=4)

    # ── Hilo productor: síntesis TTS → archivos temporales ──────────────────
    def _productor():
        beep_emitido = False
        try:
            for frase in frases_iter:
                frase_limpia = limpiar_para_tts(frase)
                if not frase_limpia:
                    continue
                tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
                ruta = tmp.name
                tmp.close()
                sintetizado = False
                for intento in range(2):
                    try:
                        asyncio.run(
                            asyncio.wait_for(
                                _generar_audio_edge(frase_limpia, voz, ruta),
                                timeout=8,
                            )
                        )
                        sintetizado = True
                        break
                    except Exception as e:
                        logging.warning("[STR] TTS intento %d falló: %s", intento + 1, e)
                if sintetizado:
                    cola.put(ruta)
                else:
                    ruta_wav = ruta[:-4] + ".wav"
                    if _generar_audio_sapi_windows(frase_limpia, ruta_wav):
                        logging.info("[STR] Usando voz local de respaldo (Windows SAPI5).")
                        try:
                            os.remove(ruta)
                        except Exception:
                            pass
                        cola.put(ruta_wav)
                    else:
                        # Fallback sonoro solo en la primera frase fallida
                        if not beep_emitido and sys.platform == "win32":
                            beep_emitido = True
                            try:
                                import winsound
                                winsound.MessageBeep()
                            except Exception:
                                pass
                        # Limpiar los temporales vacíos y no encolar
                        for ruta_tmp in (ruta, ruta_wav):
                            try:
                                if os.path.exists(ruta_tmp):
                                    os.remove(ruta_tmp)
                            except Exception:
                                pass
        except Exception as e:
            logging.error("[STR] Error en hilo productor de TTS: %s", e)
        finally:
            # Centinela: indica al consumidor que no hay más frases
            cola.put(None)

    hilo = threading.Thread(target=_productor, daemon=True, name="tts-streaming-producer")
    hilo.start()

    # ── Consumidor: reproduce en orden en el hilo actual ────────────────────
    primer_audio = True
    hablando_notificado = False
    try:
        while True:
            ruta = cola.get()
            if ruta is None:
                break
            try:
                with _LOCK_AUDIO:
                    if not pygame.mixer.get_init():
                        pygame.mixer.init()
                    pygame.mixer.music.load(ruta)
                    # Disparar on_start solo antes del PRIMER sample de audio
                    if primer_audio:
                        if callable(on_start):
                            on_start()
                        _disparar_callback_habla(True)
                        hablando_notificado = True
                        primer_audio = False
                    pygame.mixer.music.play()
                    while pygame.mixer.music.get_busy():
                        time.sleep(0.05)
                    pygame.mixer.music.unload()
            except Exception as e:
                logging.error("[STR] Error reproduciendo frase: %s", e)
            finally:
                with _LOCK_AUDIO:
                    try:
                        pygame.mixer.music.unload()
                    except Exception:
                        pass
                try:
                    os.remove(ruta)
                except Exception:
                    pass
    finally:
        if hablando_notificado:
            _disparar_callback_habla(False)

    hilo.join(timeout=2)


if __name__ == "__main__":

    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")
    mensaje_prueba = "¡Hola! Soy Jinx, tu asistente de voz local. El módulo de voz está listo."
    logging.info("Módulo de síntesis de voz (TTS) - Jinx")
    logging.info('Generando y reproduciendo: "%s"', mensaje_prueba)
    reproducir_voz(mensaje_prueba)
    logging.info("Reproducción finalizada.")

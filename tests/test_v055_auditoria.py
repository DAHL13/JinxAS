"""
tests/test_v055_auditoria.py
============================
Pruebas de regresión para los 12 hallazgos de la auditoría v0.5.5 (AUD-01 a AUD-12):
- AUD-01: Concurrencia UI/voz (ApiPanel, ControladorPanel, WebViewLogHandler)
- AUD-02: Integridad de memoria_rag (rollback de lectura con FAISS real, persistencia de mtime,
          hard-split sin puntuación, bloqueo de fallback posicional, symlinks fuera de bóveda)
- AUD-03: Timeout HTTP de Ollama, errores a mitad de stream sin corromper contexto,
          tok_sec en primer chunk, cierre final con usar_tools=False
- AUD-04: Ausencia de rutas personales hardcodeadas en código, scripts y docs
- AUD-05: Caché persistente de frases del sistema en voz.py, cancelación por evento_detener,
          calibración única cada INTERVALO_CALIBRACION_SEG propagada a comandos
- AUD-06: Mejoras de rendimiento y precedencia en jinxas/ui/panel.html
- AUD-07: Validación de dotfiles/COM0/LPT0 en memoria.py, os.makedirs bajo try/except,
          symlinks en buscar_nota, URL_CLIMA escapada y límite 16 KB en obtener_clima
- AUD-08: Enlaces Markdown en TTS, listas numeradas/paréntesis en extraer_frases,
          match exacto en verificar_ollama, puntuación en wake word, CLI estricta
"""
from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import re
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import numpy as np
import pytest

from jinxas import (
    __main__ as main_module,
    cerebro,
    config,
    herramientas,
    interfaz,
    memoria,
    memoria_rag,
    metricas,
    orquestador,
    percepcion,
    voz,
)

_RAIZ = Path(__file__).resolve().parent.parent


def _cerrar_coro(coro, *args, **kwargs):
    if hasattr(coro, "close"):
        coro.close()


# ===========================================================================
# AUD-01: Concurrencia UI / voz
# ===========================================================================


def test_aud01_limpiar_memoria_ui_no_muta_contexto_desde_hilo_ui():
    """limpiar_memoria_ui solo activa evento_reinicio sin borrar _contexto desde el hilo UI."""
    ev_reinicio = threading.Event()
    contexto = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "qué tal"},
    ]
    api = interfaz.ApiPanel(evento_reinicio=ev_reinicio)
    api.contexto = contexto

    api.limpiar_memoria_ui()

    assert ev_reinicio.is_set() is True
    assert len(api.contexto) == 3  # No hubo mutación cross-thread


def test_aud01_controlador_panel_sincroniza_satelites_y_castea_enteros():
    """ControladorPanel guarda el último estado de satélites, lo reenvía en sincronizar y castea ints."""
    ctrl = interfaz.ControladorPanel()
    ctrl.actualizar_estado("2")
    ctrl.actualizar_satelite("1", "1", "Centinela", "Escuchando...")
    ctrl.actualizar_satelite(3, 1, "Bóveda", "consultar_boveda")

    ventana = MagicMock()
    ctrl.vincular_ventana(ventana, auto_sincronizar=False)
    ctrl.sincronizar()

    llamadas = [c.args[0] for c in ventana.evaluate_js.call_args_list]
    assert any("window.jinxUI.setEstado(2)" in s for s in llamadas)
    assert any("window.jinxUI.actualizarSatelite(1, 1," in s and "Centinela" in s for s in llamadas)
    assert any("window.jinxUI.actualizarSatelite(3, 1," in s and "consultar_boveda" in s for s in llamadas)


def test_aud01_webview_log_handler_evita_reentrancia():
    """Si evaluate_js dispara otro logging.info, el guardia reentrante evita recursión infinita."""
    enviados: list[str] = []
    logger_prueba = logging.getLogger("jinxas.test_reentrancia")
    logger_prueba.setLevel(logging.INFO)
    logger_prueba.propagate = False

    ventana = MagicMock()

    def _eval_reentrante(js):
        enviados.append(js)
        if len(enviados) == 1:
            logger_prueba.info("mensaje reentrante interno")

    ventana.evaluate_js.side_effect = _eval_reentrante
    handler = interfaz.WebViewLogHandler(ventana)
    logger_prueba.addHandler(handler)
    try:
        logger_prueba.info("mensaje inicial")
    finally:
        logger_prueba.removeHandler(handler)

    assert len(enviados) == 1
    assert "mensaje inicial" in enviados[0]


# ===========================================================================
# AUD-02: Integridad del motor RAG
# ===========================================================================


class _ModeloFalsoRealFaiss:
    def __init__(self, dim: int = 8):
        self.dim = dim
        self.encode_calls = 0

    def get_sentence_embedding_dimension(self) -> int:
        return self.dim

    def encode(self, textos, **_kwargs):
        self.encode_calls += 1
        vecs = np.zeros((len(textos), self.dim), dtype=np.float32)
        for i, txt in enumerate(textos):
            h = hashlib.sha1(txt.encode("utf-8"), usedforsecurity=False).digest()
            arr = np.frombuffer(h[: self.dim], dtype=np.uint8).astype(np.float32) + 1.0
            vecs[i] = arr / np.linalg.norm(arr)
        return vecs


def test_aud02_fallo_lectura_nota_modificada_no_corrompe_faiss_ni_manifiesto(tmp_path, monkeypatch):
    """Si leer una nota modificada falla, el índice FAISS real y el manifiesto conservan los vectores previos."""
    faiss = pytest.importorskip("faiss")
    assert hasattr(faiss, "IndexIDMap2")

    vault = tmp_path / "vault"
    vault.mkdir()
    nota = vault / "arquitectura.md"
    nota.write_text("# Arquitectura\n\nDiseño original de JinxAS.", encoding="utf-8")

    monkeypatch.setattr(config, "RUTA_VAULT", str(vault))
    monkeypatch.setattr(config, "RUTA_CACHE", str(vault / ".jinx_cache"))
    monkeypatch.setattr(config, "MAX_CHARS_CHUNK", 900)
    monkeypatch.setattr(memoria_rag, "_indice", None)
    monkeypatch.setattr(memoria_rag, "_fragmentos", [])
    monkeypatch.setattr(memoria_rag, "_origenes", [])
    monkeypatch.setattr(memoria_rag, "_indexando", False)

    modelo = _ModeloFalsoRealFaiss(dim=8)
    monkeypatch.setattr(memoria_rag, "_obtener_modelo", lambda: modelo)

    total_inicial = memoria_rag.construir_indice()
    assert total_inicial >= 1
    assert memoria_rag._indice.ntotal == total_inicial

    # Modificar nota para forzar actualización incremental
    nota.write_text("# Arquitectura\n\nContenido actualizado pero ilegible al leer.", encoding="utf-8")
    os.utime(nota, (nota.stat().st_atime + 5, nota.stat().st_mtime + 5))

    # Simular error de lectura UTF-8 cuando construir_indice intente leer la nota modificada
    real_open = open

    def _open_con_fallo(path, mode="r", *args, **kwargs):
        if str(path).endswith("arquitectura.md") and "r" in mode and "b" not in mode:
            raise OSError("Archivo bloqueado temporalmente")
        return real_open(path, mode, *args, **kwargs)

    memoria_rag._indice = None
    with patch("builtins.open", side_effect=_open_con_fallo):
        total_post = memoria_rag.construir_indice()

    assert total_post == total_inicial
    assert memoria_rag._indice.ntotal == total_inicial
    manifiesto = json.loads((vault / ".jinx_cache" / "manifiesto.json").read_text(encoding="utf-8"))
    assert "arquitectura.md" in manifiesto
    assert len(manifiesto["arquitectura.md"]["ids"]) == total_inicial


def test_aud02_persiste_mtime_cuando_sha1_no_cambio(tmp_path, monkeypatch):
    """Un cambio de mtime con mismo SHA-1 persiste el nuevo mtime para evitar recomputar SHA-1."""
    pytest.importorskip("faiss")
    vault = tmp_path / "vault"
    vault.mkdir()
    nota = vault / "estable.md"
    nota.write_text("# Estable\n\nMismo contenido.", encoding="utf-8")

    monkeypatch.setattr(config, "RUTA_VAULT", str(vault))
    monkeypatch.setattr(config, "RUTA_CACHE", str(vault / ".jinx_cache"))
    monkeypatch.setattr(memoria_rag, "_indice", None)
    monkeypatch.setattr(memoria_rag, "_fragmentos", [])
    monkeypatch.setattr(memoria_rag, "_origenes", [])
    modelo = _ModeloFalsoRealFaiss(dim=8)
    monkeypatch.setattr(memoria_rag, "_obtener_modelo", lambda: modelo)

    memoria_rag.construir_indice()
    assert modelo.encode_calls == 1

    nuevo_mtime = nota.stat().st_mtime + 20.0
    os.utime(nota, (nuevo_mtime, nuevo_mtime))

    memoria_rag._indice = None
    memoria_rag.construir_indice()
    assert modelo.encode_calls == 1  # No re-vectorizó

    manifiesto = json.loads((vault / ".jinx_cache" / "manifiesto.json").read_text(encoding="utf-8"))
    assert abs(manifiesto["estable.md"]["mtime"] - os.path.getmtime(nota)) < 1e-3

    # En la siguiente corrida no debe necesitar recalcular SHA-1
    memoria_rag._indice = None
    with patch.object(memoria_rag, "_sha1_archivo", side_effect=AssertionError("No debió recalcular SHA-1")):
        memoria_rag.construir_indice()


def test_aud02_dividir_en_chunks_hard_split_bloque_sin_puntuacion():
    """Un bloque continuo de 1500 chars sin signos de puntuación se parte respetando max_chars."""
    bloque = "x" * 1500
    chunks = memoria_rag.dividir_en_chunks(bloque, "Doc", max_chars=400)
    assert len(chunks) >= 4
    for ch in chunks:
        cuerpo = ch.removeprefix("Doc\n")
        assert len(cuerpo) <= 400


def test_aud02_buscar_semantica_no_usa_fallback_posicional_si_existe_mapa_id(monkeypatch):
    """Si los fragmentos tienen _id, un ID inexistente no debe resolverse por posición."""
    indice_falso = MagicMock()
    indice_falso.ntotal = 1
    indice_falso.search.return_value = (
        np.array([[0.99]], dtype=np.float32),
        np.array([[0]], dtype=np.int64),
    )

    monkeypatch.setattr(memoria_rag, "_indice", indice_falso)
    monkeypatch.setattr(
        memoria_rag,
        "_fragmentos",
        [{"_id": 42, "texto": "real", "archivo": "real.md"}],
    )
    monkeypatch.setattr(memoria_rag, "_origenes", ["real.md"])
    monkeypatch.setattr(memoria_rag, "_obtener_modelo", lambda: _ModeloFalsoRealFaiss(dim=8))

    res = memoria_rag.buscar_semantica("consulta", top_k=1)
    assert "no se encontró información relevante" in res.lower()
    assert "real.md" not in res


def test_aud02_construir_indice_ignora_symlink_fuera_de_boveda(tmp_path, monkeypatch):
    """Los symlinks dentro del vault que apuntan fuera son omitidos durante la indexación."""
    pytest.importorskip("faiss")
    vault = tmp_path / "vault"
    vault.mkdir()
    externo = tmp_path / "externo.md"
    externo.write_text("# Secreto externo\n\nNo indexar.", encoding="utf-8")
    (vault / "interna.md").write_text("# Interna\n\nSí indexar.", encoding="utf-8")

    enlace = vault / "escape.md"
    usa_mock_realpath = False
    try:
        os.symlink(externo, enlace)
    except OSError:
        enlace.write_text("# Secreto externo\n\nNo indexar.", encoding="utf-8")
        usa_mock_realpath = True

    monkeypatch.setattr(config, "RUTA_VAULT", str(vault))
    monkeypatch.setattr(config, "RUTA_CACHE", str(vault / ".jinx_cache"))
    monkeypatch.setattr(memoria_rag, "_indice", None)
    monkeypatch.setattr(memoria_rag, "_fragmentos", [])
    monkeypatch.setattr(memoria_rag, "_origenes", [])
    monkeypatch.setattr(memoria_rag, "_obtener_modelo", lambda: _ModeloFalsoRealFaiss(dim=8))

    real_realpath = os.path.realpath
    if usa_mock_realpath:
        monkeypatch.setattr(
            memoria_rag.os.path,
            "realpath",
            lambda p: str(externo) if os.path.basename(str(p)) == "escape.md" else real_realpath(p),
        )

    memoria_rag.construir_indice()
    archivos = {f["archivo"] for f in memoria_rag._fragmentos}
    assert "interna.md" in archivos
    assert "escape.md" not in archivos


# ===========================================================================
# AUD-03: Resiliencia Ollama, streaming y rondas de herramientas
# ===========================================================================


def test_aud03_configurar_timeout_ollama_aplica_httpx_timeout(monkeypatch):
    """configurar_timeout_ollama configura connect y read timeout reales sobre httpx.Client."""
    cliente_http = httpx.Client()
    fake_wrapper = MagicMock(_client=cliente_http)
    monkeypatch.setattr(cerebro.ollama, "_client", fake_wrapper, raising=False)
    monkeypatch.setattr(config, "OLLAMA_CONNECT_TIMEOUT_SEG", 4.5)
    monkeypatch.setattr(config, "OLLAMA_TIMEOUT_SEG", 45.0)

    try:
        cerebro.configurar_timeout_ollama()
        assert cliente_http.timeout.connect == 4.5
        assert cliente_http.timeout.read == 45.0
    finally:
        cliente_http.close()


def test_aud03_stream_error_en_primer_chunk_no_contamina_contexto():
    """Un chunk con _error=True en streaming no debe añadir el mensaje de error al historial."""
    contexto = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hola"},
    ]
    tiempos: dict = {}
    cron = metricas.CronometroTurno()

    def _stream_fallo(_ctx):
        yield {"message": {"role": "assistant", "content": "No pude pensar bien."}, "_error": True}

    with patch("jinxas.__main__.procesar_pensamiento_stream", side_effect=_stream_fallo), \
         patch("jinxas.__main__.config.ATAJOS", False):
        resp = main_module.ejecutar_turno_streaming("hola", contexto, tiempos, cron)

    assert "No pude pensar" in resp
    assert len(contexto) == 2  # system + user (NO assistant de error)
    assert "tts" not in tiempos


def test_aud03_stream_error_a_mitad_de_texto_no_contamina_contexto():
    """Si _error=True llega tras chunks parciales, no se persiste texto parcial en contexto."""
    contexto = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "explica"},
    ]
    tiempos: dict = {}
    cron = metricas.CronometroTurno()

    def _stream_parcial(_ctx):
        yield {"message": {"role": "assistant", "content": "Inicio parcial. "}}
        yield {"message": {"role": "assistant", "content": "Error de conexión."}, "_error": True}

    def _consumir(frases_iter, **_kwargs):
        list(frases_iter)

    with patch("jinxas.__main__.procesar_pensamiento_stream", side_effect=_stream_parcial), \
         patch("jinxas.__main__.reproducir_frases_streaming", side_effect=_consumir), \
         patch("jinxas.__main__.config.ATAJOS", False):
        resp = main_module.ejecutar_turno_streaming("explica", contexto, tiempos, cron)

    assert "Error de conexión" in resp
    assert len(contexto) == 2  # No se agrega assistant truncado


def test_aud03_stream_extrae_tok_sec_de_primer_chunk():
    """Si el primer chunk ya trae eval_count/eval_duration, se calcula tiempos['tok_sec']."""
    contexto = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "di algo"},
    ]
    tiempos: dict = {}
    cron = metricas.CronometroTurno()

    def _stream_unico(_ctx):
        yield {
            "message": {"role": "assistant", "content": "Respuesta única."},
            "eval_count": 25,
            "eval_duration": 500_000_000,
        }

    with patch("jinxas.__main__.procesar_pensamiento_stream", side_effect=_stream_unico), \
         patch("jinxas.__main__.reproducir_frases_streaming", side_effect=lambda it, **kw: list(it)), \
         patch("jinxas.__main__.config.ATAJOS", False):
        main_module.ejecutar_turno_streaming("di algo", contexto, tiempos, cron)

    assert tiempos["tok_sec"] == 50.0


def test_aud03_cierre_ronda_final_desactiva_tools():
    """Al alcanzar MAX_RONDAS_TOOLS, la síntesis final se pide con usar_tools=False."""
    contexto = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "qué hora es"},
    ]
    llamadas_usar_tools: list[bool] = []

    def _fake_llm(_ctx, usar_tools=True):
        llamadas_usar_tools.append(usar_tools)
        if usar_tools:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "obtener_fecha_hora", "arguments": {}}}],
            }
        return {"role": "assistant", "content": "Son las 12:00 según las consultas."}

    with patch("jinxas.__main__.procesar_pensamiento", side_effect=_fake_llm), \
         patch("jinxas.__main__.ejecutar_herramienta", return_value="12:00"), \
         patch("jinxas.__main__.config.ATAJOS", False):
        texto = main_module.ejecutar_turno(contexto)

    assert texto == "Son las 12:00 según las consultas."
    assert llamadas_usar_tools[-1] is False


# ===========================================================================
# AUD-04: Sin rutas personales hardcodeadas
# ===========================================================================


def test_aud04_sin_rutas_personales_en_codigo_scripts_y_docs():
    """No debe existir ninguna ruta C:\\Users\\ ni el usuario personal en código, scripts o docs."""
    patron = re.compile(r"C:\\Users\\|Pcrz", re.IGNORECASE)
    objetivos: list[Path] = []
    for carpeta in ("jinxas", "scripts", "docs"):
        base = _RAIZ / carpeta
        if base.is_dir():
            for p in base.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".py", ".ps1", ".md", ".html", ".js", ".yml", ".yaml", ".toml"}:
                    objetivos.append(p)
    for raiz_doc in ("README.md", "CHANGELOG.md", "pyproject.toml"):
        p = _RAIZ / raiz_doc
        if p.is_file():
            objetivos.append(p)

    hallazgos: list[str] = []
    for archivo in objetivos:
        contenido = archivo.read_text(encoding="utf-8", errors="ignore")
        if patron.search(contenido):
            hallazgos.append(str(archivo.relative_to(_RAIZ)))

    assert hallazgos == [], f"Se encontraron rutas personales en: {hallazgos}"


# ===========================================================================
# AUD-05: Rendimiento de voz, cancelación y calibración de VAD
# ===========================================================================


def test_aud05_cache_frases_sistema_evita_segunda_sintesis(tmp_path, monkeypatch):
    """La segunda reproducción de 'Dime' reutiliza el clip cacheado en disco sin llamar a Edge-TTS."""
    monkeypatch.setattr(config, "RUTA_CACHE", str(tmp_path / "cache"))
    sintesis = 0

    async def _edge_async(texto, v, ruta):
        nonlocal sintesis
        sintesis += 1
        Path(ruta).write_bytes(b"FAKE_MP3_BYTES")

    with patch.object(voz, "_generar_audio_edge", new=_edge_async), \
         patch("jinxas.voz.pygame.mixer.get_init", return_value=True), \
         patch("jinxas.voz.pygame.mixer.music") as mock_music:
        mock_music.get_busy.return_value = False
        voz.reproducir_voz("Dime")
        voz.reproducir_voz("Dime")

    assert sintesis == 1
    assert mock_music.load.call_count == 2


def test_aud05_evento_detener_interrumpe_reproducir_voz():
    """Activar evento_detener durante la reproducción debe invocar pygame.mixer.music.stop()."""
    detener = threading.Event()
    llamadas = 0

    def _busy_luego_detener():
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            detener.set()
            return True
        return True

    with patch("jinxas.voz.asyncio.run", side_effect=_cerrar_coro), \
         patch("jinxas.voz.asyncio.wait_for", new=_cerrar_coro), \
         patch("jinxas.voz.pygame.mixer.get_init", return_value=True), \
         patch("jinxas.voz.pygame.mixer.music") as mock_music, \
         patch("jinxas.voz.os.remove"):
        mock_music.get_busy.side_effect = _busy_luego_detener
        voz.reproducir_voz("Frase interrumpible", evento_detener=detener)

    mock_music.stop.assert_called_once()


def test_aud05_calibracion_vad_unica_y_propagada_a_comandos(monkeypatch):
    """_asegurar_calibracion calibra una sola vez dentro del intervalo y propaga energy_threshold."""
    monkeypatch.setattr(percepcion, "_CALIBRACIONES_RECONOCEDOR", {})
    rec_centinela = MagicMock()
    rec_centinela.energy_threshold = 420.0
    rec_comandos = MagicMock()
    rec_comandos.energy_threshold = 300.0
    monkeypatch.setattr(percepcion, "_RECONOCEDOR_COMANDOS", rec_comandos)

    fuente = MagicMock()
    percepcion._asegurar_calibracion(rec_centinela, fuente, panel=None)
    percepcion._asegurar_calibracion(rec_centinela, fuente, panel=None)

    rec_centinela.adjust_for_ambient_noise.assert_called_once_with(fuente, duration=1)
    assert rec_comandos.energy_threshold == 420.0


# ===========================================================================
# AUD-06: Panel 16-bit (caché por satélite, precedencia subMode y rAF)
# ===========================================================================


def test_aud06_panel_html_optimizaciones_y_valores_por_defecto():
    """panel.html mantiene defaults reales, caché por satélite, precedencia RAG y control de rAF."""
    html = (_RAIZ / "jinxas" / "ui" / "panel.html").read_text(encoding="utf-8")
    assert "MODELO_LLM: 'qwen2.5:3b'" in html
    assert "satCache" in html
    assert "function startAnimLoop(" in html
    assert "function stopAnimLoop(" in html
    # Precedencia: consultar_boveda/rag debe evaluarse antes que el branch genérico de tools
    idx_rag = html.find("consultar_boveda")
    idx_tool = html.find("if (h === 3) {")
    assert idx_tool != -1 and idx_rag > idx_tool
    bloque_h3 = html[idx_tool : idx_tool + 900]
    assert "ninguna activa" in bloque_h3
    assert bloque_h3.find("consultar_boveda") < bloque_h3.find("subMode = 'tool'")


# ===========================================================================
# AUD-07: Seguridad de bóveda y herramientas
# ===========================================================================


def test_aud07_normalizar_nombre_bloquea_dotfiles_y_com0_lpt0():
    """Nombres con punto inicial (.md, .secreto, ...md) y COM0/LPT0 se sanean correctamente."""
    for raro in (".md", ".secreto", "...md", "..."):
        res = memoria._normalizar_nombre_archivo(raro)
        assert not res.startswith("."), f"Generó dotfile: {res!r}"
        assert res.endswith(".md")

    for disp in ("COM0", "com0", "LPT0", "lpt0"):
        res = memoria._normalizar_nombre_archivo(disp)
        assert res.lower() != f"{disp.lower()}.md"
        assert res.endswith(".md")


def test_aud07_guardar_nota_captura_error_en_makedirs(tmp_path, monkeypatch):
    """Si os.makedirs falla al guardar nota, guardar_nota retorna error controlado."""
    monkeypatch.setattr(config, "RUTA_VAULT", str(tmp_path / "inaccesible"))
    monkeypatch.setattr(memoria, "RUTA_VAULT", str(tmp_path / "inaccesible"))
    with patch("jinxas.memoria.os.makedirs", side_effect=PermissionError("sin permiso")):
        res = memoria.guardar_nota("Prueba", "Contenido")
    assert "error" in res.lower()


def test_aud07_buscar_nota_ignora_symlink_fuera_de_boveda(tmp_path, monkeypatch):
    """buscar_nota no lee archivos apuntados por symlinks que escapen de la bóveda."""
    vault = tmp_path / "vault"
    vault.mkdir()
    fuera = tmp_path / "privado.md"
    fuera.write_text("clave_ultrasensible_123", encoding="utf-8")
    (vault / "normal.md").write_text("contenido normal", encoding="utf-8")

    enlace = vault / "link_malicioso.md"
    usa_mock_realpath = False
    try:
        os.symlink(fuera, enlace)
    except OSError:
        enlace.write_text("clave_ultrasensible_123", encoding="utf-8")
        usa_mock_realpath = True

    monkeypatch.setattr(config, "RUTA_VAULT", str(vault))
    monkeypatch.setattr(memoria, "RUTA_VAULT", str(vault))

    real_realpath = os.path.realpath
    if usa_mock_realpath:
        monkeypatch.setattr(
            memoria.os.path,
            "realpath",
            lambda p: str(fuera) if os.path.basename(str(p)) == "link_malicioso.md" else real_realpath(p),
        )

    res = memoria.buscar_nota("clave_ultrasensible_123")
    assert "no se encontraron" in res.lower()
    assert "link_malicioso" not in res


def test_aud07_url_clima_escapa_slash_y_rechaza_cuerpo_gigante(monkeypatch):
    """URL_CLIMA escapa '/' en JINX_CIUDAD y obtener_clima rechaza respuestas > 16 KB."""
    monkeypatch.setenv("JINX_CIUDAD", "Puebla/Centro")
    try:
        importlib.reload(config)
        assert "Puebla%2FCentro" in config.URL_CLIMA
    finally:
        monkeypatch.delenv("JINX_CIUDAD", raising=False)
        importlib.reload(config)

    monkeypatch.setattr(herramientas, "_cache_clima", (0.0, ""))
    resp_gigante = MagicMock(status_code=200, text="A" * 20000)
    with patch("jinxas.herramientas.requests.get", return_value=resp_gigante):
        res = herramientas.obtener_clima()
    assert "error" in res.lower()


# ===========================================================================
# AUD-08: Bugs menores (TTS links, listas, verificar_ollama, wake word, CLI)
# ===========================================================================


def test_aud08_tts_enlaces_markdown_y_frases_listas_parentesis():
    """limpiar_para_tts conserva el texto visible de enlaces Markdown y extraer_frases maneja listas/paréntesis."""
    assert voz.limpiar_para_tts("Mira [Google](https://google.com) ahora") == "Mira Google ahora"
    assert list(voz.extraer_frases(["Pasos:\n1. Primero. 2. Segundo."])) == [
        "Pasos:\n1. Primero.",
        "2. Segundo.",
    ]
    assert list(voz.extraer_frases(["Ver (ej. Python) ahora. Listo."])) == [
        "Ver (ej. Python) ahora.",
        "Listo.",
    ]


def test_aud08_verificar_ollama_coincidencia_exacta():
    """verificar_ollama exige coincidencia exacta y solo acepta :latest cuando el modelo no tiene tag."""
    fake_list = MagicMock(return_value={"models": [{"model": "qwen2.5:3b-instruct-q4_0"}, {"model": "llama3:latest"}]})
    with patch("jinxas.__main__.ollama.list", fake_list):
        with pytest.raises(RuntimeError):
            main_module.verificar_ollama("qwen2.5:3b")
        # Sin etiqueta, acepta :latest
        main_module.verificar_ollama("llama3")


def test_aud08_wakeword_tolera_puntuacion():
    """coincide_wakeword debe reconocer 'Jinx!' o '¿Jinx?' sin que la puntuación rompa fuzz.ratio."""
    assert percepcion.coincide_wakeword("Jinx!", config.VARIANTES_WAKEWORD) is True
    assert percepcion.coincide_wakeword("¿Jinx?", config.VARIANTES_WAKEWORD) is True


def test_aud08_cli_rechaza_flag_desconocido():
    """_parsear_args_cli debe rechazar flags desconocidos con SystemExit."""
    with pytest.raises(SystemExit):
        main_module._parsear_args_cli(["--demoo"])


def test_aud10_orquestador_reutilizado_por_main():
    """El orquestador existe como módulo dedicado y expone las primitivas de turno."""
    assert callable(orquestador.ejecutar_turno_clasico)
    assert callable(orquestador.ejecutar_turno_stream)
    assert callable(orquestador.llamar_llm)


def test_aud03_stream_tool_calls_tardios_y_error_en_primer_tc():
    """Cubre tool_calls tardíos en mitad de texto y _error durante consumo de primer_tc."""
    # Caso 1: tool_calls tardíos en stream de texto → ejecuta herramienta y responde en ronda 2
    contexto = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "revisa hora"},
    ]
    tiempos: dict = {}
    cron = metricas.CronometroTurno()
    ronda = 0

    def _stream_tardio(_ctx, usar_tools=True):
        nonlocal ronda
        ronda += 1
        if ronda == 1:
            yield {"message": {"role": "assistant", "content": "Consulto..."}}
            yield {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": "obtener_fecha_hora", "arguments": {}}}],
                }
            }
        else:
            yield {"message": {"role": "assistant", "content": "Son las 10:00."}}

    with patch("jinxas.__main__.procesar_pensamiento_stream", side_effect=_stream_tardio), \
         patch("jinxas.__main__.ejecutar_herramienta", return_value="10:00"), \
         patch("jinxas.__main__.reproducir_frases_streaming", side_effect=lambda it, **kw: list(it)), \
         patch("jinxas.__main__.config.ATAJOS", False):
        resp = main_module.ejecutar_turno_streaming("revisa hora", contexto, tiempos, cron)

    assert resp == "Son las 10:00."

    # Caso 2: _error a mitad de un stream que inició con primer_tc → no contamina contexto ni corre tools
    contexto2 = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "abre algo"},
    ]
    tiempos2: dict = {}

    def _stream_tc_error(_ctx, usar_tools=True):
        yield {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "obtener_fecha_hora", "arguments": {}}}],
            }
        }
        yield {"message": {"role": "assistant", "content": "Fallo en tool stream"}, "_error": True}

    with patch("jinxas.__main__.procesar_pensamiento_stream", side_effect=_stream_tc_error), \
         patch("jinxas.__main__.ejecutar_herramienta") as mock_tool, \
         patch("jinxas.__main__.config.ATAJOS", False):
        resp2 = main_module.ejecutar_turno_streaming("abre algo", contexto2, tiempos2, cron)

    assert "Fallo en tool stream" in resp2
    assert len(contexto2) == 2
    mock_tool.assert_not_called()


def test_aud05_cerrar_audio_y_evento_detener_global():
    """cerrar_audio detiene y libera pygame.mixer; evento_detener global cancela antes de reproducir."""
    with patch("jinxas.voz.pygame.mixer.get_init", return_value=True), \
         patch("jinxas.voz.pygame.mixer.music") as mock_music, \
         patch("jinxas.voz.pygame.mixer.quit") as mock_quit:
        voz.cerrar_audio()
        mock_music.stop.assert_called_once()
        mock_music.unload.assert_called_once()
        mock_quit.assert_called_once()

    detener = threading.Event()
    detener.set()
    voz.establecer_evento_detener(detener)
    try:
        with patch("jinxas.voz.pygame.mixer.music") as mock_music:
            voz.reproducir_voz("No debe sonar")
            mock_music.play.assert_not_called()
    finally:
        voz.establecer_evento_detener(None)


def test_aud01_controlador_crear_ventana_y_actualizar_detalle():
    """ControladorPanel.crear_ventana acepta api externa y actualizar_detalle delega al satélite 1."""
    ctrl = interfaz.ControladorPanel()
    api_externa = interfaz.ApiPanel()
    ventana_fake = MagicMock()

    with patch("webview.create_window", return_value=ventana_fake) as mock_create:
        v = ctrl.crear_ventana(ruta_html="panel.html", api=api_externa)

    assert v is ventana_fake
    assert ctrl.api is api_externa
    assert mock_create.call_args.kwargs["js_api"] is api_externa

    ctrl.actualizar_detalle(2, "Whisper", "Listo")
    assert any("actualizarSatelite(2, 1," in c.args[0] for c in ventana_fake.evaluate_js.call_args_list)


def test_aud03_cerebro_mensaje_objeto_y_permitir_herramientas():
    """procesar_pensamiento convierte respuestas objeto y respeta permitir_herramientas=False."""
    class _MsgObj:
        role = "assistant"
        content = "Respuesta objeto"
        tool_calls = None

    class _RespObj:
        eval_count = 20
        eval_duration = 1_000_000_000
        prompt_eval_count = 50
        message = _MsgObj()

    with patch("jinxas.cerebro.ollama.chat", return_value=_RespObj()) as mock_chat:
        res = cerebro.procesar_pensamiento([{"role": "user", "content": "hola"}], permitir_herramientas=False)

    assert res["content"] == "Respuesta objeto"
    assert res["tok_sec"] == 20.0
    assert mock_chat.call_args.kwargs["tools"] is None


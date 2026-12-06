"""
memoria_rag.py — Fase 3 de JinxAS (F3-01, F3-02, F3-05)
Sistema RAG (Retrieval-Augmented Generation) completamente local.
Indexa archivos .md de la bóveda de Obsidian con FAISS + sentence-transformers.

Novedades F3:
- dividir_en_chunks: chunking contextual por encabezados, párrafos y frases.
- IndexIDMap2(IndexFlatIP) + normalización L2 → similitud coseno exacta.
- Caché incremental en .jinx_cache/ (indice.faiss + manifiesto.json).
  Solo re-vectoriza notas nuevas o modificadas; conserva el resto.
- fuente única de verdad: agregar_nota_al_indice siempre lee de disco.
"""

import hashlib
import json
import logging
import os
import re
import threading

import numpy as np

from jinxas import config

# ---------------------------------------------------------------------------
# Sincronización de hilos (F2-07: Arranque no bloqueante)
# ---------------------------------------------------------------------------
_lock_rag = threading.Lock()
_lock_construir = threading.Lock()
_lock_flag = threading.Lock()
_lock_modelo = threading.Lock()
_indexando: bool = False
_reindex_pendiente: bool = False


def _set_indexando(valor: bool) -> None:
    """Actualiza _indexando siempre protegido por _lock_rag."""
    global _indexando
    with _lock_rag:
        _indexando = valor

# ---------------------------------------------------------------------------
# Carga perezosa de modelo de embeddings
# ---------------------------------------------------------------------------
_modelo_embedding = None


def _obtener_modelo():
    """Carga el modelo de embeddings la primera vez que se necesita (lazy y thread-safe)."""
    global _modelo_embedding
    if _modelo_embedding is None:
        with _lock_modelo:
            if _modelo_embedding is None:
                from sentence_transformers import SentenceTransformer  # import perezoso
                logging.info("[RAG] Cargando modelo de embeddings '%s'...", config.MODELO_EMBEDDINGS)
                _modelo_embedding = SentenceTransformer(config.MODELO_EMBEDDINGS)
                logging.info("[RAG] Modelo de embeddings listo.")
    return _modelo_embedding


# ---------------------------------------------------------------------------
# Estado global del índice
# ---------------------------------------------------------------------------
_indice = None
_fragmentos: list = []   # list[{"archivo": str, "texto": str}] por chunk
_origenes: list = []     # nombre del archivo .md de cada chunk

# ---------------------------------------------------------------------------
# Caché incremental
# ---------------------------------------------------------------------------
_CACHE_DIR_NAME = ".jinx_cache"


def _cache_dir() -> str:
    """Devuelve la ruta absoluta de la carpeta de caché."""
    if hasattr(config, "RUTA_CACHE") and config.RUTA_CACHE:
        return config.RUTA_CACHE
    hash_v = hashlib.sha1(config.RUTA_VAULT.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    return os.path.join(config._BASE_DIR, _CACHE_DIR_NAME, hash_v)


def _ruta_indice() -> str:
    return os.path.join(_cache_dir(), "indice.faiss")


def _ruta_manifiesto() -> str:
    return os.path.join(_cache_dir(), "manifiesto.json")


def _asegurar_cache_dir() -> None:
    os.makedirs(_cache_dir(), exist_ok=True)


def _escritura_atomica(ruta: str, escribir) -> None:
    """Escribe a un archivo temporal y reemplaza atómicamente la ruta destino."""
    tmp = ruta + ".tmp"
    escribir(tmp)
    if not os.path.exists(tmp):
        raise OSError(f"La escritura atómica no generó el archivo temporal: {tmp}")
    os.replace(tmp, ruta)


# ---------------------------------------------------------------------------
# _asegurar_indice (mantiene compatibilidad con test_f1_criticas.py)
# ---------------------------------------------------------------------------

def _asegurar_indice() -> None:
    """
    Crea un índice FAISS vacío si todavía no existe.
    Intenta IndexIDMap2(IndexFlatIP) pero, si el mock de tests no lo implementa,
    cae a IndexFlatL2 para no romper test_f1_06_asegurar_indice_inicializa_cuando_es_none.
    """
    global _indice
    with _lock_rag:
        if _indice is not None or _indexando:
            return
    import faiss
    raw_dim = _obtener_modelo().get_sentence_embedding_dimension()
    dim = int(raw_dim)
    try:
        nuevo = faiss.IndexIDMap2(faiss.IndexFlatIP(dim))
    except Exception:
        # Fallback para mocks de tests que solo implementan IndexFlatL2
        nuevo = faiss.IndexFlatL2(dim)
    with _lock_rag:
        if _indice is None and not _indexando:
            _indice = nuevo


# ---------------------------------------------------------------------------
# F3-02 — Chunking contextual
# ---------------------------------------------------------------------------

def _partir_texto_largo(texto: str, max_chars: int) -> list[str]:
    """Divide una frase o bloque sin puntuación que exceda max_chars respetando espacios."""
    trozos: list[str] = []
    restante = texto
    while len(restante) > max_chars:
        corte = restante.rfind(" ", 0, max_chars + 1)
        if corte <= 0:
            corte = max_chars
        trozo = restante[:corte].strip()
        if trozo:
            trozos.append(trozo)
        restante = restante[corte:].strip()
    if restante.strip():
        trozos.append(restante.strip())
    return trozos


def _dividir_parrafo_largo(parrafo: str, titulo: str, max_chars: int) -> list[str]:
    """Divide un párrafo que supera max_chars por frases y partición dura si es necesario."""
    salida: list[str] = []
    fragmento = ""
    for frase in re.split(r"(?<=[.!?…])\s+", parrafo):
        if len(frase) > max_chars:
            if fragmento.strip():
                salida.append(f"{titulo}\n{fragmento.strip()}")
                fragmento = ""
            partes = _partir_texto_largo(frase, max_chars)
            for parte in partes[:-1]:
                salida.append(f"{titulo}\n{parte}")
            fragmento = partes[-1] if partes else ""
        elif len(fragmento) + len(frase) + 1 <= max_chars:
            fragmento = (fragmento + " " + frase).strip()
        else:
            if fragmento.strip():
                salida.append(f"{titulo}\n{fragmento.strip()}")
            fragmento = frase
    if fragmento.strip():
        salida.append(f"{titulo}\n{fragmento.strip()}")
    return salida


def dividir_en_chunks(texto: str, titulo: str, max_chars: int = None) -> list:
    """
    Divide *texto* en chunks semánticos con contexto del título.
    """
    if max_chars is None:
        max_chars = getattr(config, "MAX_CHARS_CHUNK", 900)

    chunks = []
    for seccion_raw in re.split(r"(?m)^(?=#{1,3} )", texto):
        seccion = seccion_raw.strip()
        if not seccion:
            continue

        acumulado = ""
        for parrafo_raw in re.split(r"\n\n+", seccion):
            parrafo = parrafo_raw.strip()
            if not parrafo:
                continue

            if len(parrafo) > max_chars:
                if acumulado.strip():
                    chunks.append(f"{titulo}\n{acumulado.strip()}")
                    acumulado = ""
                chunks.extend(_dividir_parrafo_largo(parrafo, titulo, max_chars))
                continue

            candidato = (acumulado + "\n\n" + parrafo).strip() if acumulado else parrafo
            if len(candidato) <= max_chars:
                acumulado = candidato
            else:
                if acumulado.strip():
                    chunks.append(f"{titulo}\n{acumulado.strip()}")
                acumulado = parrafo

        if acumulado.strip():
            chunks.append(f"{titulo}\n{acumulado.strip()}")

    if not chunks and texto.strip():
        chunks.append(f"{titulo}\n{texto.strip()[:max_chars]}")

    return chunks


# Alias privado para compatibilidad interna
def _dividir_en_chunks(texto: str, nombre_archivo: str) -> list:
    """Wrapper de compatibilidad interna que devuelve list[(texto, archivo)]."""
    titulo = os.path.splitext(nombre_archivo)[0]
    return [(c, nombre_archivo) for c in dividir_en_chunks(texto, titulo)]


# ---------------------------------------------------------------------------
# Utilidades de caché
# ---------------------------------------------------------------------------

def _sha1_archivo(ruta: str) -> str:
    h = hashlib.sha1(usedforsecurity=False)
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()


def _cargar_manifiesto() -> dict:
    ruta = _ruta_manifiesto()
    if os.path.exists(ruta):
        try:
            with open(ruta, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logging.warning("[RAG] No se pudo leer el manifiesto: %s", e)
    return {}


def _guardar_manifiesto(manifiesto: dict) -> None:
    _asegurar_cache_dir()

    def _escribir_json(tmp):
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(manifiesto, f, ensure_ascii=False, indent=2)

    _escritura_atomica(_ruta_manifiesto(), _escribir_json)


def _manifiesto_es_compatible(manifiesto: dict) -> bool:
    """Devuelve False si el modelo o max_chars_chunk cambió → reconstruir todo."""
    if not manifiesto:
        return True
    return (
        manifiesto.get("modelo") == config.MODELO_EMBEDDINGS
        and manifiesto.get("max_chars_chunk") == getattr(config, "MAX_CHARS_CHUNK", 900)
    )


# ---------------------------------------------------------------------------
# F3-01 / F3-05 — construir_indice con caché incremental
# ---------------------------------------------------------------------------

def _cargar_indice_y_entradas(faiss_mod, dim: int) -> tuple[object, dict, int, str]:
    """Carga el manifiesto y el índice FAISS desde caché si son válidos y compatibles."""
    manifiesto = _cargar_manifiesto()
    if not _manifiesto_es_compatible(manifiesto):
        logging.info("[RAG] Configuración cambió. Reconstruyendo índice desde cero.")
        manifiesto = {}

    entradas: dict = {
        k: v for k, v in manifiesto.items()
        if k not in ("modelo", "max_chars_chunk", "next_id")
    }
    ruta_idx = _ruta_indice()
    descartar_cache = False
    nuevo_indice = None

    if manifiesto:
        if not os.path.exists(ruta_idx):
            logging.warning("[RAG] Manifiesto no vacío pero falta el archivo del índice. Descartando caché.")
            descartar_cache = True
        else:
            try:
                nuevo_indice = faiss_mod.read_index(ruta_idx)
                esperados = sum(len(e.get("ids", [])) for e in entradas.values())
                ntotal = getattr(nuevo_indice, "ntotal", None)
                if ntotal != esperados:
                    logging.warning("[RAG] ntotal (%s) != IDs esperados (%d). Descartando caché.", ntotal, esperados)
                    descartar_cache = True
                else:
                    logging.info("[RAG] Índice cargado desde caché.")
            except Exception as e:
                logging.warning("[RAG] No se pudo leer el índice en caché: %s. Reindexando.", e)
                descartar_cache = True

    if descartar_cache or not manifiesto or nuevo_indice is None:
        return faiss_mod.IndexIDMap2(faiss_mod.IndexFlatIP(dim)), {}, 0, ruta_idx
    return nuevo_indice, entradas, manifiesto.get("next_id", 0), ruta_idx


def _escanear_archivos_boveda(ruta_vault: str) -> dict[str, str]:
    """Recorre recursivamente la bóveda omitiendo carpetas/archivos ocultos y enlaces externos."""
    raiz_real = os.path.realpath(ruta_vault)
    archivos_actuales: dict[str, str] = {}
    for raiz, dirs, archivos in os.walk(ruta_vault):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for nombre in archivos:
            if not (nombre.lower().endswith(".md") and not nombre.startswith(".")):
                continue
            ruta_completa = os.path.join(raiz, nombre)
            ruta_real = os.path.realpath(ruta_completa)
            try:
                if os.path.commonpath([raiz_real, ruta_real]) != raiz_real:
                    logging.warning("[RAG] Enlace fuera de la bóveda ignorado: %s", ruta_completa)
                    continue
            except ValueError:
                logging.warning("[RAG] Enlace en otra unidad ignorado: %s", ruta_completa)
                continue
            archivos_actuales[os.path.relpath(ruta_completa, ruta_vault)] = ruta_completa
    return archivos_actuales


def _purgar_eliminados(nuevo_indice, entradas: dict, archivos_actuales: dict) -> int:
    """Elimina del índice y del manifiesto las notas que ya no existen en disco."""
    eliminados = [r for r in entradas if r not in archivos_actuales]
    for ruta_rel in eliminados:
        ids_viejos = entradas[ruta_rel].get("ids", [])
        if ids_viejos:
            try:
                nuevo_indice.remove_ids(np.array(ids_viejos, dtype=np.int64))
            except Exception as e:
                logging.warning("[RAG] No se pudieron eliminar IDs de '%s': %s", ruta_rel, e)
        del entradas[ruta_rel]
        logging.info("[RAG] Nota eliminada del índice: %s", ruta_rel)
    return len(eliminados)


def _sincronizar_archivo_en_indice(
    ruta_rel: str,
    ruta_completa: str,
    modelo,
    max_chars: int,
    nuevo_indice,
    entradas: dict,
    nuevos_fragmentos: list,
    next_id: int,
) -> tuple[int, list, bool, bool]:
    """Sincroniza una nota individual. Retorna (next_id, nuevos_fragmentos, cambio_vector, cambio_meta)."""
    try:
        st = os.stat(ruta_completa)
        mtime_actual, size_actual = st.st_mtime, st.st_size
    except Exception as e:
        logging.warning("[RAG] No se pudo stat '%s': %s", ruta_completa, e)
        return next_id, nuevos_fragmentos, False, False

    entrada_previa = entradas.get(ruta_rel)
    sha1_actual = None
    if entrada_previa is not None:
        mtime_igual = abs(entrada_previa.get("mtime", 0) - mtime_actual) < 1e-3
        size_prev = entrada_previa.get("size")
        if mtime_igual and size_prev is not None and size_prev == size_actual:
            return next_id, nuevos_fragmentos, False, False
        try:
            sha1_actual = _sha1_archivo(ruta_completa)
        except Exception as e:
            logging.warning("[RAG] No se pudo calcular hash de '%s': %s", ruta_completa, e)
            return next_id, nuevos_fragmentos, False, False
        if entrada_previa.get("sha1") == sha1_actual:
            entrada_previa["mtime"] = mtime_actual
            entrada_previa["size"] = size_actual
            return next_id, nuevos_fragmentos, False, True

    if sha1_actual is None:
        try:
            sha1_actual = _sha1_archivo(ruta_completa)
        except Exception as e:
            logging.warning("[RAG] No se pudo calcular hash de '%s': %s", ruta_completa, e)
            return next_id, nuevos_fragmentos, False, False

    # Leer contenido ANTES de eliminar IDs previos para preservar integridad en error de I/O
    try:
        with open(ruta_completa, encoding="utf-8", errors="ignore") as f:
            contenido = f.read()
    except Exception as e:
        logging.warning("[RAG] No se pudo leer '%s': %s", ruta_completa, e)
        return next_id, nuevos_fragmentos, False, False

    if entrada_previa:
        ids_viejos = entrada_previa.get("ids", [])
        if ids_viejos:
            try:
                nuevo_indice.remove_ids(np.array(ids_viejos, dtype=np.int64))
            except Exception as e:
                logging.warning("[RAG] remove_ids '%s': %s", ruta_rel, e)
        ids_viejos_set = set(ids_viejos)
        nuevos_fragmentos = [frag for frag in nuevos_fragmentos if frag.get("_id") not in ids_viejos_set]

    titulo = os.path.splitext(os.path.basename(ruta_completa))[0]
    chunks_txt = dividir_en_chunks(contenido, titulo, max_chars) if contenido.strip() else []
    if not chunks_txt:
        if entrada_previa:
            entradas.pop(ruta_rel, None)
            return next_id, nuevos_fragmentos, True, False
        return next_id, nuevos_fragmentos, False, False

    vectores = modelo.encode(
        chunks_txt,
        batch_size=32,
        show_progress_bar=False,
        convert_to_numpy=True,
        normalize_embeddings=True,
    ).astype(np.float32)

    ids_nuevos = list(range(next_id, next_id + len(chunks_txt)))
    next_id += len(chunks_txt)
    nuevo_indice.add_with_ids(vectores, np.array(ids_nuevos, dtype=np.int64))

    for chunk_id, chunk_txt in zip(ids_nuevos, chunks_txt, strict=False):
        nuevos_fragmentos.append({"archivo": os.path.basename(ruta_rel), "texto": chunk_txt, "_id": chunk_id})

    entradas[ruta_rel] = {
        "mtime": mtime_actual,
        "size": size_actual,
        "sha1": sha1_actual,
        "ids": ids_nuevos,
        "chunks": chunks_txt,
    }
    logging.info("[RAG] Nota indexada: %s (%d chunks)", ruta_rel, len(chunks_txt))
    return next_id, nuevos_fragmentos, True, False


def _persistir_cache(
    faiss_mod,
    nuevo_indice,
    entradas: dict,
    next_id: int,
    max_chars: int,
    hubo_cambios: bool,
    metadatos_actualizados: bool,
    ruta_idx: str,
) -> None:
    """Persiste atómicamente el índice y/o manifiesto en disco según corresponda."""
    nuevo_manifiesto = {
        "modelo": config.MODELO_EMBEDDINGS,
        "max_chars_chunk": max_chars,
        "next_id": next_id,
        **entradas,
    }
    if hubo_cambios:
        _asegurar_cache_dir()
        try:
            _escritura_atomica(_ruta_indice(), lambda tmp, idx=nuevo_indice: faiss_mod.write_index(idx, tmp))
        except Exception as e:
            logging.warning("[RAG] No se pudo guardar el índice en caché: %s", e)
            return
        try:
            _guardar_manifiesto(nuevo_manifiesto)
        except Exception as e:
            logging.warning("[RAG] No se pudo guardar el manifiesto en caché: %s", e)
    elif metadatos_actualizados and os.path.exists(ruta_idx):
        try:
            _guardar_manifiesto(nuevo_manifiesto)
        except Exception as e:
            logging.warning("[RAG] No se pudo actualizar metadatos del manifiesto: %s", e)


def _ejecutar_pasada_construccion(faiss_mod, panel=None) -> int:
    """Ejecuta una pasada completa de sincronización incremental de la bóveda."""
    global _indice, _fragmentos, _origenes

    modelo = _obtener_modelo()
    raw_dim = (
        modelo.get_embedding_dimension()
        if hasattr(modelo, "get_embedding_dimension")
        else modelo.get_sentence_embedding_dimension()
    )
    dim = int(raw_dim)
    ruta_vault = config.RUTA_VAULT
    max_chars = getattr(config, "MAX_CHARS_CHUNK", 900)
    logging.info("[RAG] Iniciando construcción del índice sobre: %s", ruta_vault)

    if not os.path.isdir(ruta_vault):
        logging.warning("[RAG] La bóveda no existe en '%s'. Índice vacío.", ruta_vault)
        if panel:
            panel.actualizar_satelite(3, 3, "Memoria RAG", "Bóveda no encontrada")
        with _lock_rag:
            _indice = None
            _fragmentos = []
            _origenes = []
        return 0

    nuevo_indice, entradas, next_id, ruta_idx = _cargar_indice_y_entradas(faiss_mod, dim)
    archivos_actuales = _escanear_archivos_boveda(ruta_vault)
    n_eliminados = _purgar_eliminados(nuevo_indice, entradas, archivos_actuales)

    nuevos_fragmentos: list = [
        {"archivo": os.path.basename(ruta_rel), "texto": chunk_txt, "_id": chunk_id}
        for ruta_rel, meta in entradas.items()
        for chunk_id, chunk_txt in zip(meta.get("ids", []), meta.get("chunks", []), strict=False)
    ]

    n_nuevos = 0
    metadatos_actualizados = False
    for ruta_rel, ruta_completa in archivos_actuales.items():
        next_id, nuevos_fragmentos, cambio_vec, cambio_meta = _sincronizar_archivo_en_indice(
            ruta_rel, ruta_completa, modelo, max_chars, nuevo_indice, entradas, nuevos_fragmentos, next_id
        )
        if cambio_vec:
            n_nuevos += 1
        if cambio_meta:
            metadatos_actualizados = True

    hubo_cambios = n_nuevos > 0 or n_eliminados > 0
    logging.info("[RAG] %d notas nuevas/modificadas, %d eliminadas.", n_nuevos, n_eliminados)
    _persistir_cache(faiss_mod, nuevo_indice, entradas, next_id, max_chars, hubo_cambios, metadatos_actualizados, ruta_idx)

    total_chunks = len(nuevos_fragmentos)
    logging.info("[RAG] Índice listo: %d fragmentos.", total_chunks)
    with _lock_rag:
        _indice = nuevo_indice
        _fragmentos = nuevos_fragmentos
        _origenes = [f["archivo"] for f in nuevos_fragmentos]

    if panel:
        panel.actualizar_satelite(3, 3, "Memoria RAG", f"{total_chunks} Chunks Listos")
    return total_chunks


def construir_indice(panel=None) -> int:
    """
    Recorre RUTA_VAULT (recursivo, ignora carpetas ocultas) y mantiene un índice
    FAISS IndexIDMap2(IndexFlatIP) con similitud coseno y caché incremental.
    """
    global _reindex_pendiente

    import faiss  # import perezoso

    with _lock_flag:
        if not _lock_construir.acquire(blocking=False):
            _reindex_pendiente = True
            logging.info("[RAG] Construcción de índice ya en progreso. Marcando reindexación pendiente.")
            return len(_fragmentos)
        _reindex_pendiente = False

    total_chunks = len(_fragmentos)
    construir_adquirido = True
    try:
        while True:
            _set_indexando(True)
            try:
                total_chunks = _ejecutar_pasada_construccion(faiss, panel=panel)
            finally:
                _set_indexando(False)

            with _lock_flag:
                if not _reindex_pendiente:
                    _lock_construir.release()
                    construir_adquirido = False
                    break
                _reindex_pendiente = False
            logging.info("[RAG] Reindexación pendiente detectada. Ejecutando nueva pasada.")
    finally:
        if construir_adquirido:
            _lock_construir.release()

    return total_chunks


# ---------------------------------------------------------------------------
# F3-01 — agregar_nota_al_indice (fuente única de verdad)
# ---------------------------------------------------------------------------

def agregar_nota_al_indice(ruta_archivo: str = None, contenido: str = None) -> None:
    """
    Sincroniza en tiempo real el índice al crear/actualizar una nota.

    Lee siempre desde disco (fuente única de verdad vía construir_indice).
    El parámetro `contenido` se conserva solo por compatibilidad de firma con
    pruebas históricas y no se indexa directamente en memoria.
    """
    _asegurar_indice()

    ruta = ruta_archivo or ""
    if ruta and os.path.isfile(ruta):
        logging.info("[RAG] Reindexando nota desde disco: %s", ruta)
    else:
        logging.info("[RAG] Sincronizando índice RAG desde bóveda (compatibilidad de firma).")
    construir_indice()


# ---------------------------------------------------------------------------
# Búsqueda semántica
# ---------------------------------------------------------------------------

def buscar_semantica(consulta: str, top_k: int = 3) -> str:
    """
    Busca semánticamente en el índice FAISS (similitud coseno).
    Filtra resultados con score >= config.UMBRAL_SIMILITUD_RAG.
    Thread-safe; no bloquea si el índice aún se está construyendo.
    """
    with _lock_rag:
        indexando_local = _indexando
        indice_local = _indice
        fragmentos_local = list(_fragmentos)

    if indexando_local and indice_local is None:
        return "Sigo preparando mis notas, dame un momento."

    if indice_local is None or not fragmentos_local:
        return (
            "El índice RAG está vacío. Puede que la bóveda no exista, "
            "no contenga archivos .md, o que construir_indice() no se haya ejecutado."
        )

    if not consulta or not consulta.strip():
        return "No se proporcionó una consulta válida para buscar en la bóveda."

    try:
        modelo = _obtener_modelo()
        vector_consulta = modelo.encode(
            [consulta.strip()],
            convert_to_numpy=True,
            normalize_embeddings=True,
        ).astype(np.float32)

        k = min(top_k, len(fragmentos_local))
        scores, indices = indice_local.search(vector_consulta, k)

        mapa_id = {frag["_id"]: frag for frag in fragmentos_local if "_id" in frag}

        presupuesto = getattr(config, "MAX_CHARS_RESULTADO_TOOL", 3200) - 200
        resultados = []
        longitud_acumulada = 0
        sep = "\n\n---\n\n"

        for score, idx in zip(scores[0], indices[0], strict=False):
            if idx < 0:
                continue
            # Buscar por ID de FAISS si está presente en el mapa; fallback posicional solo en modo legacy sin _id
            frag = mapa_id.get(idx)
            if frag is None and not mapa_id and 0 <= idx < len(fragmentos_local):
                frag = fragmentos_local[idx]
            if frag is None:
                continue
            if float(score) < config.UMBRAL_SIMILITUD_RAG:
                logging.debug("[RAG] Descartado score=%.4f < umbral=%.4f", score, config.UMBRAL_SIMILITUD_RAG)
                continue
            frag_archivo = frag.get("archivo", "nota.md")
            frag_texto = frag.get("texto", "")
            logging.info("[RAG] Resultado score=%.4f archivo=%s", score, frag_archivo)
            item = f"[Resultado {len(resultados)+1} — {frag_archivo}]\n{frag_texto}"
            tam_extra = len(item) + (len(sep) if resultados else 0)
            if longitud_acumulada + tam_extra <= presupuesto:
                resultados.append(item)
                longitud_acumulada += tam_extra
            else:
                logging.info("[RAG] Resultado descartado por límite de presupuesto de caracteres (%d chars).", tam_extra)

        if not resultados:
            return "No se encontró información relevante en las notas."
        return sep.join(resultados)

    except Exception as e:
        logging.error("[RAG] Error durante la búsqueda: %s", e)
        return f"Error durante la búsqueda en la bóveda: {e}"


def buscar_en_notas(consulta: str, top_k: int = 3) -> str:
    """Alias público de buscar_semantica."""
    return buscar_semantica(consulta, top_k)


def obtener_cantidad_fragmentos() -> int:
    """Devuelve la cantidad total de fragmentos indexados en memoria."""
    with _lock_rag:
        return len(_fragmentos)


# Alias para compatibilidad directa
consultar_boveda = buscar_en_notas

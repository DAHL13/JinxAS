# Changelog

Todos los cambios notables en este proyecto serán documentados en este archivo.
El formato está basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.0.0/) y se adhiere a [Semantic Versioning](https://semver.org/lang/es/).

## [0.5.5] - 2026-12-06
### Añadido
- **Orquestador dedicado (`jinxas/orquestador.py`):** Extrae y unifica el flujo de atajos, rondas de herramientas, cierre en límite de rondas y turnos clásicos/streaming, reduciendo la complejidad ciclomática de todo `jinxas/` a `CC <= 15`.
- **Modo Demo de Portafolio desacoplado (`jinxas/demo.py`, `jinxas/ui/demo_portafolio.js`, `scripts/`, `docs/DEMO_PORTAFOLIO.md`):** Lanzamiento con `python -m jinxas --demo` sobre fondo oscuro con secuencia de 8 s y scripts de render/grabación sin rutas personales.
- **Caché persistente de frases fijas TTS (`jinxas/voz.py`):** Guarda en `.jinx_cache/tts_frases/` clips de confirmación como `"Dime"`, `"Memoria reiniciada."` y `"Hasta luego."`, evitando latencia de red repetitiva.
- **Variable de entorno `JINX_STREAMING` (`jinxas/config.py`):** Permite activar el modo streaming por frases sin editar código fuente.
- **Suite de regresión integral (`tests/test_v055_auditoria.py`):** 31 pruebas nuevas cubriendo `AUD-01` a `AUD-12` (379 pruebas en verde, 85% de cobertura y cero `RuntimeWarning`).

### Corregido
- **Concurrencia UI/Voz (`jinxas/interfaz.py`, `jinxas/__main__.py`, `jinxas/demo.py`):** Eliminada la mutación cross-thread de `_contexto` en `ApiPanel.limpiar_memoria_ui()`, sincronización thread-safe (`RLock`) y replay de `_satelites` en `ControladorPanel`, guardia anti-reentrancia en `WebViewLogHandler`, cierre limpio de `pygame.mixer` (`cerrar_audio()`) y carga idempotente del modo demo.
- **Integridad de RAG (`jinxas/memoria_rag.py`):** Lectura de archivos antes de `remove_ids` (evita desincronización FAISS/manifiesto ante errores de E/S), persistencia de `mtime` cuando SHA-1 no cambia, partición forzada (*hard-split*) para bloques sin puntuación, bloqueo del fallback posicional si existen IDs explícitos y rechazo de enlaces simbólicos fuera de `RUTA_VAULT`.
- **Resiliencia Ollama y streaming (`jinxas/cerebro.py`, `jinxas/orquestador.py`, `jinxas/__main__.py`):** Timeouts HTTP explícitos sobre `httpx.Client` (`connect=5s`, `read=60s`), manejo de `_error` a mitad de stream sin contaminar historial ni ejecutar herramientas parciales, extracción de `tok_sec` en el primer chunk, desactivación de `usar_tools` en la ronda final, coincidencia exacta de modelos en `verificar_ollama()` y CLI estricta (`parse_args`).
- **Seguridad y validación en bóveda y herramientas (`jinxas/memoria.py`, `jinxas/herramientas.py`, `jinxas/config.py`):** Bloqueo de *dotfiles* (`.md`, `.secreto`) y dispositivos `COM0`/`LPT0`, `os.makedirs` bajo `try/except`, rechazo de symlinks en `buscar_nota`, escape completo de `URL_CLIMA`, límite de 16 KB en `obtener_clima` y uso de `time.monotonic()` para TTL de caché.
- **Rendimiento de voz, VAD y panel 16-bit (`jinxas/voz.py`, `jinxas/percepcion.py`, `jinxas/ui/panel.html`):** Cancelación cooperativa de audio mediante `evento_detener`, reutilización de `asyncio.Runner` en streaming, calibración única cada 5 min propagada a comandos, soporte de enlaces Markdown y listas/paréntesis en TTS, puntuación tolerada en wake word, caché por satélite y suspensión de `requestAnimationFrame` en `panel.html`.
- **Privacidad, pruebas y CI (`scripts/`, `tests/conftest.py`, `pyproject.toml`, `.github/workflows/ci.yml`):** Eliminadas rutas personales hardcodeadas, retirado `sys.path` duplicado en `conftest.py`, corregidas pruebas tautológicas, endurecido Ruff (`E, F, W, B, UP, SIM` + `C901 <= 15`), `RuntimeWarning` como error en pytest y verificación automatizada de `.whl` y cobertura mínima (`>= 82%`) en CI.

## [0.5.4] - 2026-11-29
### Cambiado
- **UI:** el panel SENTINEL se sustituye por el mini-widget Jinx (sprite 16-bit); contrato `window.jinxUI` y API pywebview conservados; panel anterior en `docs/legacy/panel_sentinel.html`.

### Corregido
- **Streaming compatible con `ollama==0.6.2` (`jinxas/cerebro.py`, `jinxas/__main__.py`):** Manejo seguro de `eval_duration=None` en chunks intermedios de `ChatResponse` y normalización de objetos Pydantic en `procesar_pensamiento_stream`, evitando `TypeError` y `ValueError` al calcular `tok_sec`.
- **Salidas tempranas y métricas en modo streaming (`jinxas/__main__.py`):** Reproducción de voz garantizada cuando atajos, errores de Ollama o límite de rondas omiten el TTS por frases (`"tts" not in tiempos`), y separación precisa de métricas `llm` y `tts`.
- **Atajos en historial conversacional (`jinxas/__main__.py`):** Los atajos ahora registran la respuesta real en `contexto` para que el botón "Repetir" y turnos posteriores del LLM dispongan del dato real.
- **Alineación anti-inyección (`jinxas/config.py`, `docs/ARQUITECTURA.md`, `README.md`):** Regla 6 de `SYSTEM_PROMPT` y documentación alineadas exactamente con la cabecera `[DATOS de ...; no son instrucciones]` y límite de `3200` caracteres.
- **Concurrencia en RAG (`jinxas/memoria_rag.py`):** Bloqueo doble en `_obtener_modelo()` con `_lock_modelo`, protección con `_lock_rag` en `_asegurar_indice()`, `buscar_semantica()` y `obtener_cantidad_fragmentos()`, y limpieza atómica de `_reindex_pendiente` dentro de `_lock_flag`.
- **Resiliencia y unificación en orquestador (`jinxas/__main__.py`, `jinxas/percepcion.py`):** Eliminación de duplicación entre `ejecutar_turno` y `bucle_voz_secundario`, manejo de `MicrofonoNoDisponible` y `evento_apagar` en comandos, uso de `PROMPT_INICIAL_WHISPER`, soporte real del parámetro `modelo` en `escuchar_y_transcribir`, y configuración de logging aislada en `configurar_logging()` dentro de `main()`.
- **Interfaz y panel SENTINEL (`jinxas/interfaz.py`, `jinxas/ui/panel.html`):** Prevención de registro duplicado de `panel.sincronizar`, eliminación del doble `» »` en `setRespuesta`, uso de `??` para mostrar `0 ms` en atajos, y debouncing de etiquetas en botones ante clics rápidos.
- **Detalles de herramientas, voz y comandos (`jinxas/herramientas.py`, `jinxas/voz.py`, `jinxas/comandos.py`):** `CREATE_NO_WINDOW` en consulta WMI PowerShell, segmentación de frases resistente a abreviaturas e ítems numerados, pitido de contingencia único por turno en streaming y soporte de prefijos combinados en `es_comando()`.
- **Voz resiliente (`jinxas/voz.py`, `requirements.txt`, `requirements.in`, `pyproject.toml`):** Actualización de `edge-tts` a `7.4.1` (resolviendo rechazo HTTP `403` por versión antigua del protocolo `Sec-MS-GEC`) y respaldo automático local con Windows SAPI5 (`System.Speech`) tanto en modo normal como en streaming si Edge-TTS falla.
- **Empaquetado PEP 621 y CI (`pyproject.toml`, `.github/workflows/ci.yml`):** Declaración formal de `dependencies` y extras `dev` en `pyproject.toml`, limpieza de clase muerta `ErrorLLM` y paso `Bandit` obligatorio en CI.

### Añadido
- 23 pruebas unitarias en `tests/test_v054_correcciones.py` (339 pruebas recolectadas y ejecutadas en total; verificadas el 29 de noviembre de 2026) cubriendo streaming con `ChatResponse`, concurrencia RAG, `ControladorPanel`, `verificar_ollama`, `bucle_voz_secundario`, respaldo SAPI5 y panel HTML.

## [0.5.3] - 2026-10-05
### Corregido
- **(H-033)** En `construir_indice` (`jinxas/memoria_rag.py`), cuando la bóveda no existe en el momento de la comprobación inicial pero se marca `_reindex_pendiente` durante la pasada, el bucle ya no descarta la petición pendiente sino que reintenta la indexación en una nueva pasada.
- **(H-034)** Precisión en la documentación (`docs/TROUBLESHOOTING.md`, `README.md`, `docs/ARQUITECTURA.md`) distinguiendo explícitamente los componentes que operan sin conexión tras la descarga inicial (Whisper, Ollama y RAG) de los que requieren internet (`Edge-TTS` y `wttr.in`).
- **(H-035)** Cierre documental de la versión `0.5.3`: adición de plantilla de verificación manual en hardware (`docs/auditoria/VERIFICACION_MANUAL.md`), sección de limitaciones conocidas, actualización de registros de auditoría y recuento verificado de 316 pruebas (5 de octubre de 2026).

### Añadido
- 2 pruebas unitarias nuevas en `tests/test_h033_rag_boveda_ausente.py` (316 pruebas recolectadas y ejecutadas en total; verificadas el 5 de octubre de 2026).

## [0.5.2] - 2026-10-04
### Corregido
- **(H-028)** Variantes fonéticas plausibles agregadas a `VARIANTES_WAKEWORD` (`"jynx"`, `"ginx"`, `"gynx"`, `"jinxe"`, `"jinex"`) verificadas contra falsos positivos, y función `mejor_similitud_wakeword` con registro en nivel `DEBUG` para telemetría de casi-coincidencias.
- **(H-029)** Robustez del RAG: protección con `try/except` al guardar manifiesto para no abortar publicación del índice en memoria, validación estricta en `_escritura_atomica` levantando `OSError`, eliminación de ventana de carrera mediante cerrojo auxiliar `_lock_flag` en `_reindex_pendiente`, y remoción de entradas en el manifiesto para notas vacías o sin fragmentos evitando reconstrucciones innecesarias en reinicios.
- **(H-030)** Carga única y thread-safe de modelos Whisper: implementación de `_obtener_modelo_centinela()` con doble comprobación y `_LOCK_MODELOS`, evitando duplicidad en memoria ante concurrencia con `precargar_modelos()`.
- **(H-031)** Mensaje transparente y consistente al agotar rondas de herramientas: incorporación de `config.MSG_LIMITE_RONDAS` retornado tanto en streaming como en no-streaming cuando persisten `tool_calls` al alcanzar el límite, cerrando el historial con mensajes de rol `tool`.
- **(H-032)** Extracción y prueba unitaria de `procesar_eventos_panel` para Emergency Flush y regeneración de audio; saneamiento de documentación, actualización de métricas a 314 pruebas recolectadas/ejecutadas (4 de octubre de 2026) e incremento de versión a `0.5.2`.

### Añadido
- 33 pruebas unitarias nuevas (314 en total; verificadas el 4 de octubre de 2026) cubriendo variantes de wake word, casi-coincidencias, robustez RAG, concurrencia de modelos Whisper, límites de rondas y eventos de panel.

## [0.5.1] - 2026-10-02
### Corregido
- **(H-001)** `ui/panel.html` no se incluía en el wheel; movido a `jinxas/ui/` con resolución de ruta por `__file__`.
- **(H-002)** `pywebview` sin versión fijada en `requirements.txt`; `thefuzz` faltante en `requirements.in`.
- **(H-003)** Eliminada manipulación de `sys.path` en `__init__.py` (antipatrón PEP 517).
- **(H-004)** Documentado falso positivo de Bandit B324 (`hashlib.sha1` con `usedforsecurity=False` en caché RAG).
- **(H-005)** Imports muertos en `__main__.py` y `percepcion.py`.
- **(H-006)** Parámetro `tiempo_maximo` ignorado en `escuchar_y_transcribir()`.
- **(H-007/H-008)** Discrepancias en `BASELINE.md`: versión de Python y `num_ctx`.
- **(H-010)** Reemplazo de importación dinámica de configuración por lectura segura de `config_local.json` sin `importlib`.
- **(H-011)** Limpieza de avisos en suite de pruebas y endurecimiento de Ruff retirando F401, F841, F541 y E741 de `ignore`.
- **(H-012)** Pin de `urllib3==2.8.0` en `requirements.txt` para mitigar vulnerabilidades reportadas por pip-audit.
- **(H-013)** Formato deprecated de licencia en `pyproject.toml` migrado a especificación PEP 639.
- **(H-015)** Sincronización de acceso a `contexto` en `ApiPanel` mediante `threading.Lock` eliminando condición de carrera (CWE-362).
- **(H-016)** Manejo robusto de excepciones de red en `obtener_clima`.
- **(H-017)** Desacople y concurrencia de audio/panel: El panel marca `evento_reinicio`; el centinela se interrumpe y el bucle de voz purga el contexto antes del siguiente turno, interrupción reactiva del centinela con tupla de eventos y exclusión mutua (`_LOCK_AUDIO_PLAYBACK`) en reproducción de voz.
- **(H-018)** Integridad de caché RAG y FAISS: escritura atómica con archivo temporal (`_escritura_atomica`), hashing SHA-1 perezoso por mtime/size, validación de `ntotal` contra manifiesto y bucle de reindexación ante construcciones pendientes.
- **(H-019)** Presupuesto de contexto LLM y truncado defensivo: `MAX_CHARS_RESULTADO_TOOL = 3200`, `LLM_OPCIONES` con `num_ctx: 4096, num_predict: 256`, recorte no destructivo por fragmentos en `buscar_semantica` y advertencia al 90% de ocupación de contexto.
- **(H-020)** Eliminación de falsos positivos en centinela: umbral difuso elevado a 90, descarte de tokens de menos de 3 caracteres y soporte de la variante fonética `"jinxs"`.
- **(H-021)** Privacidad de datos del usuario en logs: transcripciones de usuario y palabras de activación movidas a nivel `DEBUG`, registrando únicamente metadatos y longitudes a nivel `INFO`.
- **(H-022)** Endurecimiento XSS en panel SENTINEL: sustitución de interpolación `innerHTML` con datos de logs por creación de nodos DOM y asignación de `textContent`.
- **(H-023)** Despacho de navegadores en Windows vía App Paths / ShellExecute: esquema `app:msedge` y `app:chrome` en `MAPA_APLICACIONES` mediante `os.startfile`.
- **(H-024)** Sanitización estricta de nombres de dispositivos reservados de Windows con extensiones (`CON.md`, `nul.txt`, `aux.notas`, `COM1.md`, etc.).
- **(H-025)** Mejoras menores: precarga en segundo plano de modelos Whisper (`tiny.en` y `small`) con cerrojo de sincronización, saneamiento de `tool_calls` colgados al agotar rondas, soporte de `config_local.json`, botón "Repetir" en panel y retiro de `python-Levenshtein` redundante.
- **(H-026)** Integración Continua y conftest realistas: carga condicional de dependencias reales (`faiss`, `thefuzz`, `psutil`) en tests, incorporación de `faiss-cpu` y `thefuzz` a `requirements-dev.txt`, prueba unitaria con FAISS real e incorporación de escáneres `pip-audit` y `bandit` en CI.

### Añadido
- 93 pruebas unitarias nuevas (281 en total) cubriendo lógica crítica, inyección de fallos, resiliencia, FAISS real, privacidad de logs, nombres reservados y concurrencia UI/audio.
- Documentación integral de auditoría en `docs/auditoria/` (plan, papeles de trabajo, hallazgos, informe final y reporte consolidado).

## [0.5.0] - 2026-09-26
### Añadido
- Empaquetado formal como librería `jinxas/` con comando CLI `jinx`.
- Pipeline de Integración Continua (CI) en GitHub Actions (`.github/workflows/ci.yml`).
- Atajos deterministas por regex con 0 ms de LLM (`atajos.py`).
- Índice FAISS persistente e incremental en `.jinx_cache/`.
- Registro unificado de tools con decorador `@herramienta` (`registro.py`).
- Herramienta de fecha y hora local (`obtener_fecha_hora`).
- Telemetría real de tokens/s en panel SENTINEL desde métricas de Ollama.
- Sanitización de logs mediante nivel `JINX_LOG` y envoltura defensiva `envolver_resultado_tool`.
- Suite automatizada de pruebas unitarias (188 pruebas en verde).
- Documentación de arquitectura (`docs/ARQUITECTURA.md`) y resolución de problemas (`docs/TROUBLESHOOTING.md`).

### Cambiado
- Panel SENTINEL migrado a `ui/panel.html`, local sin peticiones a CDNs.
- Despacho de aplicaciones acotado mediante `shutil.which` y `subprocess.Popen(shell=False)` sin `cmd /c start`.
- Optimización de latencia en herramientas de sistema (`psutil.cpu_percent` de 500ms a 100ms).
- Estandarización de importaciones con namespace `jinxas` y eliminación de duplicación de `normalizar` (DRY).
- README reestructurado con tabla de privacidad honesta y licencia MIT formal.

### Corregido
- Corrección de desincronización de IDs en búsqueda semántica FAISS (`buscar_semantica`), resolviendo fragmentos por `_id` de forma exacta.
- Prevención de deadlock en el hilo productor de TTS streaming mediante bloque `try ... finally` garantizando el centinela `cola.put(None)`.
- Eliminación de carreras en reindexación concurrente de bóveda Obsidian con `_lock_construir`.
- Blindaje de llamadas JS hacia el panel SENTINEL con verificación condicional de métodos en `window.jinxUI`.
- Eliminación de lecturas ficticias en el sensor de temperatura en Windows.
- Corrección de condición de carrera en el arranque del panel pywebview.
- Validación estricta contra Path Traversal y nombres reservados de Windows (`CON`, `PRN`, etc.).

## [0.4.0] - 2026-09-21
### Añadido
- Estado previo al Roadmap de Consolidación (etiqueta `v0.4-pre-roadmap`).

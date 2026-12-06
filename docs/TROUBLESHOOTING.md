# Guía de Solución de Problemas (Troubleshooting) — JinxAS

Esta guía contiene soluciones prácticas y comandos exactos para diagnosticar y resolver los problemas más comunes en **Windows 10 y Windows 11**.

---

## 1. 🎤 Fallo al Instalar PyAudio en Windows

### Causa
PyAudio requiere cabeceras de `portaudio.h` si `pip` intenta compilarlo desde código fuente en lugar de usar un *wheel* precompilado.

### Solución
Instala directamente las ruedas (*wheels*) oficiales precompiladas desde PyPI para Python 3.12 (Windows 64 bits):

```powershell
python -m pip install --upgrade pip
python -m pip install --only-binary=:all: "PyAudio>=0.2.14"
```

Si tu red corporativa bloquea descargas directas, descarga manualmente el archivo `.whl` oficial (por ejemplo `PyAudio-0.2.14-cp312-cp312-win_amd64.whl`) desde PyPI e instálalo con:
```powershell
pip install .\ruta\al\archivo.whl
```

---

## 2. 🔒 Permisos de Micrófono Bloqueados en Windows

### Causa
Las directivas de privacidad de Windows 10/11 bloquean por defecto el acceso al hardware de captura de audio a aplicaciones clásicas o consolas de terminal.

### Solución
1. Abre **Configuración** de Windows (`Win + I`).
2. Dirígete a **Privacidad y seguridad** > **Micrófono**.
3. Asegúrate de activar las siguientes opciones:
   - *Acceso al micrófono*: **Activado**.
   - *Permitir que las aplicaciones accedan al micrófono*: **Activado**.
   - *Permitir que las aplicaciones de escritorio accedan al micrófono*: **Activado** (verifica que `python.exe` o tu terminal aparezca permitida).
4. Reinicia la consola donde ejecutas Jinx.

---

## 3. 🦙 Ollama no Responde o Falta Modelo

### Causa
El servicio daemon de Ollama no está ejecutándose en segundo plano, o el modelo `qwen2.5:3b` aún no ha sido descargado.

### Solución
1. **Validar si Ollama está en ejecución:**
   Abre una terminal o tu navegador y visita:
   ```text
   http://localhost:11434
   ```
   Debe responder con: `Ollama is running`.

2. **Iniciar el servicio si está detenido:**
   Abre la app de escritorio de Ollama o ejecuta en PowerShell:
   ```powershell
   ollama serve
   ```

3. **Descargar el modelo obligatorio:**
   En otra ventana de consola, ejecuta:
   ```powershell
   ollama pull qwen2.5:3b
   ```

4. **Verificar modelos instalados:**
   ```powershell
   ollama list
   ```
   Asegúrate de que `qwen2.5:3b` aparezca listado con esa etiqueta exacta.

---

## 4. 🦻 Centinela no Detecta Wake Word ("Jinx")

### Síntomas
La consola muestra `Esperando palabra de activación 'Jinx'...`, pero al hablar el sistema no responde ni cambia de estado.

### Solución
1. **Verificar micrófono predeterminado en Windows:**
   - Ve a **Configuración** > **Sistema** > **Sonido** > **Entrada**.
   - Comprueba que tu micrófono activo esté seleccionado como *Dispositivo predeterminado*.
   - Verifica que la barra de volumen de entrada se mueva por encima del 50% al hablar.

2. **Calibración de Ruido Ambiental:**
   - Durante el **primer segundo** de arranque (y automáticamente cada 5 minutos de sesión), Jinx calibra el umbral de energía (`energy_threshold`, `duration=1`) y lo comparte con el reconocedor de comandos. Guarda silencio durante ese breve intervalo inicial.

3. **Pronunciación y Variantes Fonéticas:**
   - El centinela evalúa fonéticamente variantes como `"jinx"`, `"jinks"`, `"jinxs"`, `"sphinx"` (ignorando signos de puntuación). Pronuncia de forma clara y pausada: *"Jinx"*.

---

## 5. 🔇 Síntesis de Voz sin Audio o Voz Robótica (SAPI5)

### Causa
`edge-tts` requiere conexión saliente a internet hacia los servidores de voz neuronal de Microsoft. Cuando falla o no hay red, JinxAS cambia automáticamente al respaldo offline **Windows SAPI5 (`System.Speech`)** (voz del sistema), y si tampoco hay salida de audio puede deberse al mezclador `pygame` o al volumen del sistema.

### Solución
1. **Comprobar salida de audio:**
   - Verifica que el volumen general no esté silenciado y que el dispositivo de reproducción sea el correcto.

2. **Verificar conectividad para Edge-TTS:**
   - Comprueba tu conexión a internet y prueba la síntesis manualmente con:
     ```powershell
     python -c "import edge_tts, asyncio; asyncio.run(edge_tts.Communicate('Hola, prueba de voz', 'es-MX-DaliaNeural').save('prueba.mp3'))"
     ```
   - Si genera el archivo `prueba.mp3`, Edge-TTS funciona con normalidad.

3. **Comprobar respaldo offline SAPI5:**
   - Si trabajas sin conexión, Windows usa automáticamente la primera voz instalada en español (`es-*`). Puedes instalar voces en español desde **Configuración > Hora e idioma > Voz**.

4. **Desbloqueo de Pygame Mixer:**
   - Si otra aplicación (como un DAW o juego) bloqueó el dispositivo WASAPI en modo exclusivo, ciérrala y reinicia Jinx.

---

## 6. ⚡ Activar Streaming de Respuestas en Vivo

Por defecto `STREAMING` está desactivado (`False`) para priorizar estabilidad. Para reducir el *Time to First Audio* (TTFA) reproduciendo cada frase conforme Ollama la genera, activa la variable de entorno antes de arrancar:

```powershell
$env:JINX_STREAMING = "1"
python -m jinxas
```

---

## 7. ⏳ Primer Arranque Lento

### Causa
Durante el primer inicio absoluto, las librerías descargan y guardan en caché los pesos de los modelos locales:
- **Whisper small:** ~460 MB descargados a `~/.cache/whisper`.
- **Whisper tiny.en:** ~75 MB descargados para el modo centinela.
- **Sentence-Transformers MiniLM:** ~470 MB descargados a `~/.cache/huggingface/hub`.

### Diagnóstico y Solución
- Esta demora inicial de descarga **ocurre únicamente una vez**.
- En arranques posteriores, Whisper, Ollama, RAG y el respaldo vocal SAPI5 operan completamente en local (además las frases fijas del sistema como *"Dime"* quedan cacheadas en `.jinx_cache/tts_frases/`). Edge-TTS y `wttr.in` siguen requiriendo internet cuando se utilizan.

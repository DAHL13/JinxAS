# Guion y Automatización de Demo Visual (8 segundos · Portafolio)

## 1. Las 3 interacciones más llamativas de JinxAS

Basado en el pipeline real (`percepcion.py` → `atajos.py` / `cerebro.py` / `memoria_rag.py` → `voz.py` → `ui/panel.html`):

1. **Escucha de voz offline y activación (`0.00 s – 2.40 s`)**
   - **Centinela (`Whisper tiny.en`):** Estado en reposo (`frame 0` *idle smirk*, aura cian, umbral SNR `14.2 dB`).
   - **Captura STT (`Whisper small`):** Detección del *wake word* `"Jinx"`, transición al avatar escuchando (`frame 1`), onda sonora ASCII (`▐▁▃▆█...▌ ESCUCHANDO MIC`) y aparición de la transcripción local (`» "¿Cómo está la RAM y mi nota de arquitectura?"`, `STT: 380 ms`).
2. **Reconocimiento, RAG Obsidian y ejecución de herramienta (`2.40 s – 4.70 s`)**
   - **RAG Semántico (`FAISS + MiniLM`):** Escáner cian barriendo el fondo con etiquetas `[MD]`, `◆`, `FAISS`, `01` y satélite `[H3]` recuperando fragmentos de la bóveda.
   - **Tool Calling (`@herramienta`):** Sprite pícaro `:3` (`frame 3`), partículas `⚡ ⚙ [TOOL]`, ejecución local `obtener_estado_sistema()` y telemetría `LLM: 740 ms` · `VEL: 46.4 tok/s`.
3. **Síntesis vocal con Lip-Sync 16-bit y telemetría TTFA (`4.70 s – 8.00 s`)**
   - **Voz Neural (`Edge-TTS / SAPI5 + Pygame`):** *Lip-sync* multi-frame (`0 / 1 / 4`), ecualizador lateral ASCII, notas `♪ ♫`, respuesta escrita progresivamente (*typewriter*) y `TTFA: 620 ms`.
   - **Cierre (`6.65 s – 8.00 s`):** Estado `Salida` con insignia `★ POW! ★ · ✦ READY ✦` y retorno suave a reposo en `7.75 s` para *loop* continuo.

---

## 2. Modos de ejecución del demo sobre fondo neutro oscuro

- **Ventana interactiva nativa (`pywebview`)**:
  ```powershell
  .\venv\Scripts\python.exe -m jinxas --demo
  ```
  Opciones útiles: `--frameless`, `--on-top`, `--no-loop`, `--width 600 --height 880`.
- **Renderizado determinista 30 fps sin errores GDI (Edge Headless CDP + FFmpeg)**:
  ```powershell
  .\venv\Scripts\python.exe scripts\render_demo.py
  ```
- **Captura en vivo de la ventana con FFmpeg (`gdigrab`) en tu escritorio**:
  ```powershell
  .\scripts\grabar_demo.ps1 -Frameless
  ```

---

## 3. Comandos FFmpeg listos para PowerShell

Suponiendo captura de una región exacta `600x880` en `($PosX, $PosY)` (por ejemplo, centrada en `1920x1080` en `offset_x=660`, `offset_y=100`):

```powershell
$ffmpeg = if ($env:FFMPEG_PATH) { $env:FFMPEG_PATH } else { "ffmpeg" }

# 1) Captura exacta de 8s sin audio (-an) a MP4 H.264
& $ffmpeg -y -f gdigrab -framerate 30 -offset_x 660 -offset_y 100 -video_size 600x880 -t 8 -i desktop `
  -c:v libx264 -pix_fmt yuv420p -crf 18 -preset slow -movflags +faststart -an .\docs\assets\demo\jinxas-demo.mp4

# 2) Conversión a WebM VP9 sin audio (-an)
& $ffmpeg -y -i .\docs\assets\demo\jinxas-demo.mp4 `
  -c:v libvpx-vp9 -crf 28 -b:v 0 -row-mt 1 -pix_fmt yuv420p -an .\docs\assets\demo\jinxas-demo.webm

# 3) GIF optimizado < 3 MB con paleta en 2 pasadas (palettegen + paletteuse)
& $ffmpeg -y -i .\docs\assets\demo\jinxas-demo.mp4 `
  -vf "fps=18,scale=480:-1:flags=lanczos,palettegen=max_colors=128:stats_mode=diff" .\palette.png
& $ffmpeg -y -i .\docs\assets\demo\jinxas-demo.mp4 -i .\palette.png `
  -lavfi "fps=18,scale=480:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" `
  -loop 0 -an .\docs\assets\demo\jinxas-demo.gif
Remove-Item .\palette.png
```

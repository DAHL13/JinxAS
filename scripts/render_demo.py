"""
render_demo.py — Renderizador automatizado de demo 8s (30 fps, frame-perfect) para JinxAS.

Usa Microsoft Edge Headless (CDP local en 127.0.0.1) + FFmpeg para generar
sin captura de pantalla física (sin errores GDI ni bordes de ventana):
  - docs/assets/demo/jinxas-demo.mp4   (H.264, -an sin audio)
  - docs/assets/demo/jinxas-demo.webm  (VP9, -an sin audio)
  - docs/assets/demo/jinxas-demo.gif   (palettegen + paletteuse < 3 MB)

Uso:
  .\\venv\\Scripts\\python.exe scripts\\render_demo.py
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

RAIZ = Path(__file__).resolve().parent.parent
PANEL_HTML = RAIZ / "jinxas" / "ui" / "panel.html"
OUT_DIR_DEFECTO = RAIZ / "docs" / "assets" / "demo"

LAYOUTS = {
    "portrait": (600, 880),
    "wide": (1280, 720),
}
CAPTURAS_CLAVE = [
    ("01-escucha-offline", 2.05),
    ("02-rag-y-herramientas", 4.15),
    ("03-voz-lipsync-telemetria", 5.75),
]
FPS_DEMO = 30
DURACION_DEMO = 8.0
LIMITE_GIF_BYTES = int(2.8 * 1024 * 1024)


def buscar_ffmpeg(ruta_explicita: str | None = None) -> str:
    """Localiza ffmpeg.exe en parámetro, entorno, PATH o rutas genéricas."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    candidatos = [
        ruta_explicita,
        os.environ.get("FFMPEG_PATH"),
        shutil.which("ffmpeg"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
        os.path.join(local_app_data, "ffmpeg", "bin", "ffmpeg.exe") if local_app_data else None,
    ]
    for cand in candidatos:
        if cand and Path(cand).is_file():
            return str(Path(cand))
    raise FileNotFoundError(
        "No se encontró ffmpeg.exe. Instálalo o pasa --ffmpeg <ruta_a_ffmpeg.exe>."
    )


def buscar_edge(ruta_explicita: str | None = None) -> str:
    """Localiza msedge.exe o chrome.exe en Windows."""
    candidatos = [
        ruta_explicita,
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for cand in candidatos:
        if cand and Path(cand).is_file():
            return str(Path(cand))
    raise FileNotFoundError("No se encontró Microsoft Edge ni Google Chrome.")


def puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _cdp_call(ws, msg_id: int, method: str, params: dict | None = None) -> dict:
    payload = {"id": msg_id, "method": method, "params": params or {}}
    await ws.send(json.dumps(payload))
    while True:
        raw = await ws.recv()
        data = json.loads(raw)
        if data.get("id") == msg_id:
            if "error" in data:
                raise RuntimeError(f"CDP {method} falló: {data['error']}")
            return data.get("result", {})


async def capturar_frames_cdp(
    ws_url: str,
    frames_dir: Path,
    fps: int,
    duracion: float,
    ancho: int,
    alto: int,
    wide: bool,
) -> int:
    total_frames = int(round(fps * duracion))
    msg_id = 1
    wide_js = "true" if wide else "false"

    async with websockets.connect(ws_url, max_size=32 * 1024 * 1024) as ws:
        await _cdp_call(
            ws,
            msg_id,
            "Emulation.setDeviceMetricsOverride",
            {"width": ancho, "height": alto, "deviceScaleFactor": 1, "mobile": False},
        )
        msg_id += 1

        # Esperar carga completa de fuentes, imagen base64 del sprite y API jinxUI
        for _ in range(50):
            res = await _cdp_call(
                ws,
                msg_id,
                "Runtime.evaluate",
                {
                    "expression": (
                        "Promise.resolve(document.fonts && document.fonts.ready).then(() => "
                        "Boolean(window.jinxUI && typeof window.jinxUI.renderDemoAt === 'function'))"
                    ),
                    "awaitPromise": True,
                    "returnByValue": True,
                },
            )
            msg_id += 1
            if res.get("result", {}).get("value") is True:
                break
            await asyncio.sleep(0.1)

        await _cdp_call(
            ws,
            msg_id,
            "Runtime.evaluate",
            {"expression": f"window.jinxUI.setModoPortafolio(true, {wide_js});", "returnByValue": True},
        )
        msg_id += 1

        for idx in range(total_frames):
            t_sec = idx / float(fps)
            await _cdp_call(
                ws,
                msg_id,
                "Runtime.evaluate",
                {
                    "expression": (
                        f"window.jinxUI.renderDemoAt({t_sec:.6f});"
                        "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));"
                    ),
                    "awaitPromise": True,
                },
            )
            msg_id += 1

            shot = await _cdp_call(
                ws,
                msg_id,
                "Page.captureScreenshot",
                {"format": "png", "fromSurface": True},
            )
            msg_id += 1

            png_bytes = base64.b64decode(shot["data"])
            (frames_dir / f"frame_{idx:04d}.png").write_bytes(png_bytes)

    return total_frames


def esperar_target_cdp(puerto: int, timeout: float = 12.0) -> str:
    url = f"http://127.0.0.1:{puerto}/json"
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        try:
            # Solo consulta el endpoint CDP local en 127.0.0.1
            with urllib.request.urlopen(url, timeout=1.5) as resp:  # nosec B310
                targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if "panel.html" in (t.get("url") or "") and t.get("webSocketDebuggerUrl"):
                        return str(t["webSocketDebuggerUrl"])
        except Exception:
            pass
        time.sleep(0.15)
    raise TimeoutError("Edge Headless no expuso la pestaña de panel.html a tiempo.")


def ejecutar_ffmpeg(ffmpeg_bin: str, args: list[str]) -> None:
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg falló ({res.returncode}): {res.stderr.strip()}")


def exportar_capturas(ffmpeg_bin: str, frames_dir: Path, out_dir: Path, fps: int) -> dict[str, Path]:
    """Exporta los 3 flujos representativos en .webp y .jpg (fallback) usando FFmpeg."""
    out_dir.mkdir(parents=True, exist_ok=True)
    salidas: dict[str, Path] = {}
    for nombre, t_sec in CAPTURAS_CLAVE:
        idx = int(round(t_sec * fps))
        src_png = str(frames_dir / f"frame_{idx:04d}.png")
        out_webp = out_dir / f"{nombre}.webp"
        out_jpg = out_dir / f"{nombre}.jpg"

        ejecutar_ffmpeg(
            ffmpeg_bin,
            ["-i", src_png, "-c:v", "libwebp", "-quality", "88", "-compression_level", "6", str(out_webp)],
        )
        ejecutar_ffmpeg(
            ffmpeg_bin,
            ["-i", src_png, "-q:v", "3", "-pix_fmt", "yuvj420p", str(out_jpg)],
        )
        salidas[f"{nombre}.webp"] = out_webp
        salidas[f"{nombre}.jpg"] = out_jpg
    return salidas


def exportar_formatos(
    ffmpeg_bin: str,
    frames_dir: Path,
    out_dir: Path,
    fps: int,
    wide: bool = False,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    patron_frames = str(frames_dir / "frame_%04d.png")

    mp4_path = out_dir / "jinxas-demo.mp4"
    webm_path = out_dir / "jinxas-demo.webm"
    gif_path = out_dir / "jinxas-demo.gif"
    palette_path = frames_dir / "palette.png"

    crf_mp4 = "20" if wide else "18"
    crf_webm = "30" if wide else "28"

    # 1. MP4 H.264 sin audio (-an)
    ejecutar_ffmpeg(
        ffmpeg_bin,
        [
            "-framerate", str(fps),
            "-i", patron_frames,
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-crf", crf_mp4,
            "-preset", "slow",
            "-movflags", "+faststart",
            "-an",
            str(mp4_path),
        ],
    )

    # 2. WebM VP9 sin audio (-an)
    ejecutar_ffmpeg(
        ffmpeg_bin,
        [
            "-framerate", str(fps),
            "-i", patron_frames,
            "-c:v", "libvpx-vp9",
            "-crf", crf_webm,
            "-b:v", "0",
            "-row-mt", "1",
            "-pix_fmt", "yuv420p",
            "-an",
            str(webm_path),
        ],
    )

    # 3. GIF optimizado con paleta (palettegen + paletteuse) garantizado < 2.8 MB
    if wide:
        perfiles_gif = [
            (16, 768, 128, "bayer:bayer_scale=4"),
            (15, 720, 112, "bayer:bayer_scale=3"),
            (14, 640, 96, "bayer:bayer_scale=3"),
            (12, 580, 80, "bayer:bayer_scale=3"),
        ]
    else:
        perfiles_gif = [
            (20, 480, 128, "bayer:bayer_scale=4"),
            (16, 450, 112, "bayer:bayer_scale=3"),
            (14, 420, 96, "bayer:bayer_scale=3"),
        ]

    for gif_fps, ancho_gif, max_colors, dither in perfiles_gif:
        filt_gen = f"fps={gif_fps},scale={ancho_gif}:-1:flags=lanczos,palettegen=max_colors={max_colors}:stats_mode=diff"
        ejecutar_ffmpeg(
            ffmpeg_bin,
            ["-framerate", str(fps), "-i", patron_frames, "-vf", filt_gen, str(palette_path)],
        )
        filt_use = (
            f"fps={gif_fps},scale={ancho_gif}:-1:flags=lanczos [x]; "
            f"[x][1:v] paletteuse=dither={dither}:diff_mode=rectangle"
        )
        ejecutar_ffmpeg(
            ffmpeg_bin,
            [
                "-framerate", str(fps),
                "-i", patron_frames,
                "-i", str(palette_path),
                "-lavfi", filt_use,
                "-loop", "0",
                "-an",
                str(gif_path),
            ],
        )
        if gif_path.stat().st_size < LIMITE_GIF_BYTES:
            break

    return {"mp4": mp4_path, "webm": webm_path, "gif": gif_path}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Renderiza la demo visual de 8s de JinxAS.")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR_DEFECTO, help="Carpeta destino.")
    parser.add_argument(
        "--layout",
        choices=["portrait", "wide"],
        default="portrait",
        help="Proporción de salida: portrait (600x880) o wide (1280x720).",
    )
    parser.add_argument(
        "--screenshots",
        action="store_true",
        help="Exporta las 3 capturas clave en .webp y .jpg junto al video.",
    )
    parser.add_argument("--ffmpeg", type=str, default=None, help="Ruta opcional a ffmpeg.exe.")
    parser.add_argument("--edge", type=str, default=None, help="Ruta opcional a msedge.exe.")
    args = parser.parse_args(argv)

    ancho, alto = LAYOUTS[args.layout]
    is_wide = args.layout == "wide"
    ffmpeg_bin = buscar_ffmpeg(args.ffmpeg)
    edge_bin = buscar_edge(args.edge)
    puerto = puerto_libre()
    query_layout = "&layout=wide" if is_wide else ""
    panel_uri = PANEL_HTML.resolve().as_uri() + f"?demo=portfolio{query_layout}&manual=1"

    with tempfile.TemporaryDirectory(prefix="jinxas_demo_") as tmp:
        tmp_path = Path(tmp)
        prof_dir = tmp_path / "edge_profile"
        frames_dir = tmp_path / "frames"
        prof_dir.mkdir(parents=True, exist_ok=True)
        frames_dir.mkdir(parents=True, exist_ok=True)

        proc = subprocess.Popen(
            [
                edge_bin,
                "--headless",
                "--no-first-run",
                "--disable-gpu",
                f"--user-data-dir={prof_dir}",
                f"--remote-debugging-port={puerto}",
                f"--window-size={ancho},{alto}",
                panel_uri,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            ws_url = esperar_target_cdp(puerto)
            total = asyncio.run(
                capturar_frames_cdp(ws_url, frames_dir, FPS_DEMO, DURACION_DEMO, ancho, alto, is_wide)
            )
            print(f"[render_demo] Capturados {total} frames ({ancho}x{alto}, {DURACION_DEMO:.1f}s @ {FPS_DEMO} fps)")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

        salidas: dict[str, Path] = {}
        if args.screenshots:
            salidas.update(exportar_capturas(ffmpeg_bin, frames_dir, args.out_dir, FPS_DEMO))
        salidas.update(exportar_formatos(ffmpeg_bin, frames_dir, args.out_dir, FPS_DEMO, wide=is_wide))
        for tipo, ruta in salidas.items():
            kb = ruta.stat().st_size / 1024.0
            print(f"[render_demo] {tipo:26s} -> {ruta} ({kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

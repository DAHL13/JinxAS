<#
.SYNOPSIS
    Graba en vivo la ventana de JinxAS Demo (8 segundos sobre fondo neutro oscuro)
    usando FFmpeg gdigrab y exporta MP4 (-an), WebM (-an) y GIF (< 3 MB con palettegen).

.EXAMPLE
    .\scripts\grabar_demo.ps1
    .\scripts\grabar_demo.ps1 -OutDir .\docs\assets\demo -Frameless
#>
param(
    [string]$OutDir = ".\docs\assets\demo",
    [string]$FfmpegPath = "",
    [int]$Width = 600,
    [int]$Height = 880,
    [int]$Duration = 8,
    [int]$Fps = 30,
    [switch]$Frameless
)

$ErrorActionPreference = "Stop"

# 1. Resolver FFmpeg
if (-not $FfmpegPath) {
    $cmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($cmd) {
        $FfmpegPath = $cmd.Source
    } elseif ($env:FFMPEG_PATH -and (Test-Path $env:FFMPEG_PATH)) {
        $FfmpegPath = $env:FFMPEG_PATH
    } elseif (Test-Path "C:\ffmpeg\bin\ffmpeg.exe") {
        $FfmpegPath = "C:\ffmpeg\bin\ffmpeg.exe"
    } else {
        throw "No se encontró ffmpeg.exe. Pasa -FfmpegPath <ruta> o agrégalo al PATH."
    }
}

# 2. Resolver Python del entorno virtual
$PythonBin = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }

# 3. Asegurar dimensiones pares requeridas por H.264 / VP9
if ($Width % 2 -ne 0) { $Width-- }
if ($Height % 2 -ne 0) { $Height-- }

Add-Type -AssemblyName System.Windows.Forms
$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$PosX = [Math]::Max(0, [int](($screen.Width - $Width) / 2))
$PosY = [Math]::Max(0, [int](($screen.Height - $Height) / 2))

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutAbs = (Resolve-Path $OutDir).Path
$RawMp4 = Join-Path $OutAbs "jinxas-demo-raw.mp4"
$Mp4Out = Join-Path $OutAbs "jinxas-demo.mp4"
$WebmOut = Join-Path $OutAbs "jinxas-demo.webm"
$GifOut = Join-Path $OutAbs "jinxas-demo.gif"
$Palette = Join-Path $env:TEMP ("jinxas_palette_" + [System.IO.Path]::GetRandomFileName() + ".png")

# Helper Win32 para obtener el rectángulo exacto de la ventana por título
Add-Type @"
using System;
using System.Runtime.InteropServices;
public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
public static class WinRect {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string lpClassName, string lpWindowName);
    [DllImport("user32.dll")]
    public static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")]
    public static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
    [StructLayout(LayoutKind.Sequential)]
    public struct POINT { public int X; public int Y; }
}
"@

$PyArgs = @(
    "-m", "jinxas", "--demo",
    "--on-top",
    "--no-loop",
    "--width", "$Width",
    "--height", "$Height",
    "--x", "$PosX",
    "--y", "$PosY",
    "--delay", "1.2",
    "--auto-close", "$([Math]::Round($Duration + 2.0, 1))"
)
if ($Frameless) { $PyArgs += "--frameless" }

Write-Host "[1/4] Lanzando JinxAS Portfolio Demo (${Width}x${Height} en X=$PosX, Y=$PosY)..." -ForegroundColor Cyan
$DemoProc = Start-Process -FilePath $PythonBin -ArgumentList $PyArgs -PassThru

try {
    # Esperar a que aparezca la ventana nativa
    $hwnd = [IntPtr]::Zero
    $deadline = (Get-Date).AddSeconds(12)
    while ((Get-Date) -lt $deadline) {
        $hwnd = [WinRect]::FindWindow($null, "JinxAS — Portfolio Demo")
        if ($hwnd -ne [IntPtr]::Zero) { break }
        Start-Sleep -Milliseconds 150
    }
    if ($hwnd -eq [IntPtr]::Zero) {
        throw "No se detectó la ventana 'JinxAS — Portfolio Demo'."
    }

    # Pequeña espera para el primer pintado del WebView2
    Start-Sleep -Milliseconds 900

    # Medir área cliente exacta (excluye barra de título si no es frameless)
    $rect = New-Object RECT
    [void][WinRect]::GetClientRect($hwnd, [ref]$rect)
    $pt = New-Object WinRect+POINT
    $pt.X = 0; $pt.Y = 0
    [void][WinRect]::ClientToScreen($hwnd, [ref]$pt)

    $CapX = $pt.X
    $CapY = $pt.Y
    $CapW = ($rect.Right - $rect.Left) - (($rect.Right - $rect.Left) % 2)
    $CapH = ($rect.Bottom - $rect.Top) - (($rect.Bottom - $rect.Top) % 2)
    if ($CapW -le 0 -or $CapH -le 0) {
        $CapX = $PosX; $CapY = $PosY; $CapW = $Width; $CapH = $Height
    }

    Write-Host "[2/4] Capturando región exacta (${CapW}x${CapH} en +${CapX},${CapY}) durante ${Duration}s con FFmpeg..." -ForegroundColor Cyan
    & $FfmpegPath -y -hide_banner -loglevel warning `
        -f gdigrab -framerate $Fps `
        -offset_x $CapX -offset_y $CapY -video_size "${CapW}x${CapH}" `
        -t $Duration -i desktop `
        -c:v libx264 -preset ultrafast -crf 14 -pix_fmt yuv420p -an `
        $RawMp4
    if ($LASTEXITCODE -ne 0) { throw "FFmpeg gdigrab falló con código $LASTEXITCODE" }
}
finally {
    if ($DemoProc -and -not $DemoProc.HasExited) {
        Stop-Process -Id $DemoProc.Id -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "[3/4] Convirtiendo a MP4 y WebM sin audio (-an)..." -ForegroundColor Cyan
& $FfmpegPath -y -hide_banner -loglevel warning -i $RawMp4 `
    -c:v libx264 -pix_fmt yuv420p -crf 18 -preset slow -movflags +faststart -an $Mp4Out
if ($LASTEXITCODE -ne 0) { throw "FFmpeg MP4 falló con código $LASTEXITCODE" }

& $FfmpegPath -y -hide_banner -loglevel warning -i $RawMp4 `
    -c:v libvpx-vp9 -crf 28 -b:v 0 -row-mt 1 -pix_fmt yuv420p -an $WebmOut
if ($LASTEXITCODE -ne 0) { throw "FFmpeg WebM falló con código $LASTEXITCODE" }

Write-Host "[4/4] Generando GIF optimizado con palettegen (< 3 MB)..." -ForegroundColor Cyan
& $FfmpegPath -y -hide_banner -loglevel warning -i $RawMp4 `
    -vf "fps=18,scale=480:-1:flags=lanczos,palettegen=max_colors=128:stats_mode=diff" `
    $Palette
if ($LASTEXITCODE -ne 0) { throw "FFmpeg palettegen falló con código $LASTEXITCODE" }

& $FfmpegPath -y -hide_banner -loglevel warning -i $RawMp4 -i $Palette `
    -lavfi "fps=18,scale=480:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" `
    -loop 0 -an $GifOut
if ($LASTEXITCODE -ne 0) { throw "FFmpeg GIF falló con código $LASTEXITCODE" }

Remove-Item -Force -ErrorAction SilentlyContinue $RawMp4, $Palette

Get-Item $Mp4Out, $WebmOut, $GifOut | Select-Object Name, @{N='KB';E={[math]::Round($_.Length/1KB,1)}}

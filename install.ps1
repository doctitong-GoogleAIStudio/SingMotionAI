# SingMotion AI - one-time local setup (Windows 11). Everything goes inside this folder:
# .venv (Python 3.13), tools\ffmpeg, tools\models, tools\syncnet_python, tools\torch_hub.
# Nothing system-wide is changed.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$ProgressPreference = "SilentlyContinue"

if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Creating Python 3.13 virtual environment..."
    py -3.13 -m venv .venv
}
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
Write-Host "Installing PyTorch (CUDA 12.4 build)..."
& $py -m pip install torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
Write-Host "Installing project dependencies..."
& $py -m pip install -r requirements.txt

New-Item -ItemType Directory -Force tools\models, inputs, outputs, jobs, reports | Out-Null
if (-not (Test-Path tools\ffmpeg\ffmpeg.exe)) {
    Write-Host "Downloading FFmpeg (gyan.dev release essentials build)..."
    Invoke-WebRequest "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile tools\ffmpeg.zip
    Expand-Archive tools\ffmpeg.zip -DestinationPath tools\ffmpeg_extract -Force
    $bin = Get-ChildItem tools\ffmpeg_extract -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    New-Item -ItemType Directory -Force tools\ffmpeg | Out-Null
    Copy-Item "$($bin.DirectoryName)\*" tools\ffmpeg\ -Force
    Remove-Item tools\ffmpeg.zip, tools\ffmpeg_extract -Recurse -Force
}

$models = @{
    "face_detection_yunet_2023mar.onnx"   = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
    "face_recognition_sface_2021dec.onnx" = "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"
    "face_landmarker.task"                = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
    "syncnet_v2.model"                    = "https://www.robots.ox.ac.uk/~vgg/software/lipsync/data/syncnet_v2.model"
}
foreach ($k in $models.Keys) {
    $f = "tools\models\$k"
    if (-not (Test-Path $f) -or (Get-Item $f).Length -lt 100000) {
        Write-Host "Downloading $k ..."
        curl.exe -sSL --connect-timeout 30 --max-time 1200 -o $f $models[$k]
    }
}
if (-not (Test-Path tools\syncnet_python)) {
    git clone --depth 1 https://github.com/joonson/syncnet_python.git tools\syncnet_python
}
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

Write-Host "Pre-downloading Demucs htdemucs_ft weights..."
& $py -c "import os; os.environ['TORCH_HOME']=r'tools\torch_hub'; from demucs.pretrained import get_model; get_model('htdemucs_ft'); print('demucs ok')"
& $py -m singmotion.selftest
Write-Host "`nSetup complete. Start the interface with START_SINGMOTION_AI.bat"

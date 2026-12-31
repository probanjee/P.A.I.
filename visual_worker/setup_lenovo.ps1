<#
.SYNOPSIS
    Turnkey setup & launcher for P.A.I. Secondary Worker (Lenovo Legion 5i - RTX 3050 8 GB).
    Futuristic Update + Phase 4: Qwen2.5-VL 3B (Ollama) + SAM 2.1 small + TripoSR + Blender 4.3.
    Run this on the secondary Windows machine ONLY when you are ready to pair it to HP Omen.
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$PrimaryUrl,

    [Parameter(Mandatory = $true)]
    [string]$NodeSecretHex,

    [string]$NodeId = "lenovo-legion-secondary",
    [string]$ModelsRoot = "D:\PAI_VisualModels",
    [int]$WorkerPort = 8090
)

$ErrorActionPreference = "Continue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PaiRoot = Split-Path -Parent $ScriptDir
$VenvDir = Join-Path $ModelsRoot "worker_venv"
$Sam2Dir = Join-Path $ModelsRoot "SAM2"
$TripoSrDir = Join-Path $ModelsRoot "TripoSR"
$TripoSrRepo = Join-Path $ModelsRoot "TripoSR_repo"
$BlenderDir = Join-Path $ModelsRoot "Blender"

Write-Host "=== P.A.I. Secondary Worker Setup ($NodeId) ===" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $ModelsRoot, $Sam2Dir, $TripoSrDir, $BlenderDir | Out-Null

if (-not (Test-Path (Join-Path $VenvDir "Scripts\python.exe"))) {
    Write-Host "[1/6] Creating isolated worker venv at $VenvDir ..."
    python -m venv $VenvDir
}

$Py = Join-Path $VenvDir "Scripts\python.exe"
$Pip = Join-Path $VenvDir "Scripts\pip.exe"

Write-Host "[2/6] Installing PyTorch CUDA + worker & 3D dependencies ..."
& $Py -m pip install --upgrade pip
& $Pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
& $Pip install -r (Join-Path $ScriptDir "requirements-worker.txt")

Write-Host "[3/6] Installing SAM 2.1 (SAM2_BUILD_CUDA=0 pure-PyTorch Windows safe) ..."
$env:SAM2_BUILD_CUDA = "0"
& $Pip install --no-build-isolation sam2==1.1.0

Write-Host "[4/6] Installing headless Blender 4.3.2 & TripoSR repo ..."
if (-not (Test-Path (Join-Path $BlenderDir "blender.exe"))) {
    $blZip = Join-Path $ModelsRoot "blender-4.3.2-windows-x64.zip"
    Invoke-WebRequest -Uri "https://download.blender.org/release/Blender4.3/blender-4.3.2-windows-x64.zip" -OutFile $blZip
    $tmpEx = Join-Path $ModelsRoot "_bl_tmp"
    Expand-Archive -Path $blZip -DestinationPath $tmpEx -Force
    $inner = Get-ChildItem $tmpEx -Directory | Select-Object -First 1
    Copy-Item -Path (Join-Path $inner.FullName "*") -Destination $BlenderDir -Recurse -Force
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $tmpEx, $blZip
}
& (Join-Path $BlenderDir "blender.exe") --background --factory-startup --python-expr "import bpy; bpy.ops.preferences.addon_enable(module='rigify'); print('LENOVO_RIGIFY_OK=', 'rigify' in bpy.context.preferences.addons)"
if (-not (Test-Path (Join-Path $TripoSrRepo "tsr\system.py"))) {
    git clone --depth 1 https://github.com/VAST-AI-Research/TripoSR.git $TripoSrRepo
}

Write-Host "[5/6] Pulling Qwen2.5-VL 3B (Ollama), SAM 2.1 small, and TripoSR weights ..."
ollama pull qwen2.5vl:3b
$env:PAI_SAM2_DIR = $Sam2Dir
$env:PAI_TRIPOSR_DIR = $TripoSrDir
Push-Location $PaiRoot
try {
    & $Py -m visual_engine.models_download --models sam21_small sam21_small_cfg triposr_cfg triposr_ckpt --sam2-dir $Sam2Dir --triposr-dir $TripoSrDir
} finally {
    Pop-Location
}

Write-Host "[6/6] Starting authenticated Secondary Visual Worker connecting to $PrimaryUrl ..." -ForegroundColor Green
$env:PAI_VISUAL_NODE_ID = $NodeId
$env:PAI_PRIMARY_URL = $PrimaryUrl.TrimEnd("/")
$env:PAI_VISUAL_NODE_SECRET = $NodeSecretHex
$env:PAI_WORKER_VENV_DIR = $VenvDir
$env:PAI_SAM2_DIR = $Sam2Dir
$env:PAI_TRIPOSR_DIR = $TripoSrDir
$env:PAI_BLENDER_EXE = (Join-Path $BlenderDir "blender.exe")
$env:PYTHONPATH = $PaiRoot

& $Py -m uvicorn visual_worker.worker_app:app --host 0.0.0.0 --port $WorkerPort

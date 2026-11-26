param(
    [switch]$OneFile,
    [switch]$NoInstaller,
    [switch]$NoPortable
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[build] creating .venv"
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $py) {
        & py -3.12 -m venv .venv
    } else {
        & python -m venv .venv
    }
}

$Python = $VenvPython
Write-Host "[build] installing project and build dependencies"
& $Python -m pip install --upgrade pip
& $Python -m pip install -e ".[dev]"

$Version = (& $Python -c "from ymdownloader import __version__; print(__version__)").Trim()
$Dist = Join-Path $Root "dist-windows"
$Work = Join-Path $Root "build\windows"

if (Test-Path $Dist) {
    Remove-Item -Recurse -Force $Dist
}
New-Item -ItemType Directory -Force -Path $Dist | Out-Null

$env:YMD_NAME = "YM-Downloader"
$env:YMD_ONEFILE = if ($OneFile.IsPresent) { "1" } else { "0" }

Write-Host "[build] PyInstaller ($(if ($OneFile) { 'onefile' } else { 'onedir' }))"
& $Python -m PyInstaller --clean --noconfirm --distpath $Dist --workpath $Work (Join-Path $Root "ymdownloader.spec")

if ($OneFile) {
    $built = Join-Path $Dist "YM-Downloader.exe"
    $target = Join-Path $Dist "YM-Downloader-$Version-windows-x64-portable.exe"
    if (-not (Test-Path $built)) {
        throw "PyInstaller did not create $built"
    }
    Move-Item -Force $built $target
    Write-Host "[build] ready: $target"
} else {
    $bundle = Join-Path $Dist "YM-Downloader"
    if (-not (Test-Path (Join-Path $bundle "YM-Downloader.exe"))) {
        throw "PyInstaller did not create $bundle\YM-Downloader.exe"
    }

    if (-not $NoPortable) {
        $zip = Join-Path $Dist "YM-Downloader-$Version-windows-x64-portable.zip"
        Compress-Archive -Path $bundle -DestinationPath $zip -Force
        Write-Host "[build] ready: $zip"
    }

    if (-not $NoInstaller) {
        $isccPath = $null
        $iscc = Get-Command iscc -ErrorAction SilentlyContinue
        if ($null -ne $iscc) {
            $isccPath = $iscc.Source
        } else {
            $candidates = @(
                "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
                "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
            )
            foreach ($candidate in $candidates) {
                if (Test-Path $candidate) {
                    $isccPath = $candidate
                    break
                }
            }
        }
        if ($null -eq $isccPath) {
            Write-Warning "Inno Setup (ISCC.exe) не найден — установщик пропущен. Установите Inno Setup 6 или choco install innosetup."
        } else {
            Write-Host "[build] Inno Setup installer"
            & $isccPath "/DMyAppVersion=$Version" (Join-Path $PSScriptRoot "ymdownloader.iss")
            Write-Host "[build] ready: $(Join-Path $Dist "YM-Downloader-$Version-windows-x64-setup.exe")"
        }
    }
}

Write-Host "[build] artifacts in $Dist"
Get-ChildItem $Dist | Select-Object Name, Length

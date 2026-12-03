param(
    [switch]$Clean,
    [switch]$InstallDeps
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

if ($InstallDeps) {
    python -m pip install -r requirements-build.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
}

$BuilderArgs = @(".\ragflow_kb_builder.spec", "--noconfirm")
if ($Clean) {
    $BuilderArgs += "--clean"
}

python -m PyInstaller @BuilderArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE. Please check the error output above."
}

$ExePath = Join-Path $ProjectRoot "dist\ragflow-kb-builder.exe"
if (-not (Test-Path -LiteralPath $ExePath)) {
    $Found = Get-ChildItem -Path (Join-Path $ProjectRoot "dist") -Filter "*.exe" -Recurse -ErrorAction SilentlyContinue
    if ($Found) {
        Write-Host ""
        Write-Host "PyInstaller created exe file(s), but not at the expected path:"
        foreach ($Item in $Found) {
            Write-Host "  $($Item.FullName)"
        }
        throw "Expected exe was not found: $ExePath"
    }
    throw "Build did not create any exe under dist\. Please check the PyInstaller output above."
}

$ExeItem = Get-Item -LiteralPath $ExePath
if ($ExeItem.Length -lt 1048576) {
    throw "Generated exe is unexpectedly small ($($ExeItem.Length) bytes): $ExePath. The build output is corrupted; rerun with -Clean and check PyInstaller output."
}

Write-Host ""
Write-Host "Build finished:"
Write-Host "  $ExePath"
Write-Host ""
Write-Host "Example:"
Write-Host "  .\dist\ragflow-kb-builder.exe --input_dir .\input_files --config .\config.yaml --dry_run"

# Removes Brightness Tool. Your saved settings in %APPDATA%\BrightnessTool are kept
# unless you answer yes to the last question.
param([switch]$Quiet)
$ErrorActionPreference = 'SilentlyContinue'
$Dest = Join-Path $env:LOCALAPPDATA 'BrightnessTool'

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe' OR Name='BrightnessTool.exe'" |
    Where-Object { $_.CommandLine -like '*brightness_tool*' -or $_.Name -eq 'BrightnessTool.exe' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 500

foreach ($f in 'Programs', 'Desktop', 'Startup') {
    Remove-Item (Join-Path ([Environment]::GetFolderPath($f)) 'Brightness Tool.lnk') -Force
}
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\BrightnessTool' -Recurse -Force
Remove-Item (Join-Path $Dest 'app'), (Join-Path $Dest 'venv') -Recurse -Force
Remove-Item (Join-Path $Dest 'uninstall.ps1') -Force
if (-not (Get-ChildItem $Dest -Force)) { Remove-Item $Dest -Force }

if (-not $Quiet) {
    $settings = Join-Path $env:APPDATA 'BrightnessTool'
    $a = Read-Host 'Brightness Tool removed. Also delete your calibration, presets and learned schedule? (y/N)'
    if ($a -match '^[yY]') { Remove-Item $settings -Recurse -Force }
}

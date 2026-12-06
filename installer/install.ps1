# Brightness Tool installer (per-user, no admin needed).
# Installs Python if missing, copies the app to %LOCALAPPDATA%\BrightnessTool,
# creates Start menu + desktop shortcuts and an entry in Settings > Apps for uninstalling.
$ErrorActionPreference = 'Stop'
$Version  = '0.3.0'
$Root     = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # project folder
$Dest     = Join-Path $env:LOCALAPPDATA 'BrightnessTool'
$AppDir   = Join-Path $Dest 'app'
$Venv     = Join-Path $Dest 'venv'
$Pyw      = Join-Path $Venv 'Scripts\pythonw.exe'
$UninstKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\BrightnessTool'

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

function Find-Python {
    $tries = @(
        @{ exe = 'py';     args = @('-3') },
        @{ exe = 'python'; args = @() },
        @{ exe = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"; args = @() },
        @{ exe = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"; args = @() }
    )
    foreach ($t in $tries) {
        try {
            $out = & $t.exe @($t.args + @('-c', 'import sys; print(sys.version_info >= (3, 10)); print(sys.executable)')) 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -and $out[0] -eq 'True') { return $out[1] }
        } catch { }
    }
    return $null
}

Step 'Stopping Brightness Tool if it is running'
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*brightness_tool*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Step 'Looking for Python 3.10 or newer'
$py = Find-Python
if (-not $py) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Step 'Installing Python 3.13 with winget (just for you, no admin)'
        winget install -e --id Python.Python.3.13 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
    } else {
        Step 'Downloading Python from python.org'
        $inst = Join-Path $env:TEMP 'python-installer.exe'
        Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $inst
        Start-Process $inst -ArgumentList '/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0' -Wait
        Remove-Item $inst -ErrorAction SilentlyContinue
    }
    $py = Find-Python
    if (-not $py) { throw 'Python could not be installed. Install Python 3.12+ from python.org, then run this installer again.' }
}
Write-Host "Using $py"

Step "Copying the app to $AppDir"
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
if (Test-Path $AppDir) { Remove-Item -Recurse -Force $AppDir }
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
Copy-Item -Recurse (Join-Path $Root 'brightness_tool') $AppDir
Copy-Item (Join-Path $Root 'requirements.txt'), (Join-Path $Root 'README.md') $AppDir
Copy-Item (Join-Path $Root 'installer\uninstall.ps1') $Dest -Force
Get-ChildItem -Recurse $Dest | Unblock-File -ErrorAction SilentlyContinue
Get-ChildItem -Recurse -Directory -Filter '__pycache__' $AppDir | Remove-Item -Recurse -Force

Step 'Setting up a private Python environment (tray icon libraries)'
if (-not (Test-Path $Pyw)) { & $py -m venv $Venv; if ($LASTEXITCODE) { throw 'Could not create the Python environment.' } }
& (Join-Path $Venv 'Scripts\python.exe') -m pip install --disable-pip-version-check -q --upgrade -r (Join-Path $AppDir 'requirements.txt')
if ($LASTEXITCODE) { throw 'Could not install pystray/Pillow (is the internet reachable?).' }

Step 'Creating Start menu and desktop shortcuts'
$shell = New-Object -ComObject WScript.Shell
$places = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'Brightness Tool.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Desktop'))  'Brightness Tool.lnk')
)
foreach ($p in $places) {
    $s = $shell.CreateShortcut($p)
    $s.TargetPath = $Pyw
    $s.Arguments = '-m brightness_tool'
    $s.WorkingDirectory = $AppDir
    $s.Description = 'Brightness Tool'
    $s.Save()
}
# keep an existing "start with Windows" shortcut pointing at the new install
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Brightness Tool.lnk'
if (Test-Path $startup) {
    $s = $shell.CreateShortcut($startup)
    $s.TargetPath = $Pyw; $s.Arguments = '-m brightness_tool --tray'; $s.WorkingDirectory = $AppDir; $s.Save()
}

Step 'Adding Brightness Tool to Settings > Apps (for uninstalling)'
New-Item -Force -Path $UninstKey | Out-Null
$uninst = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Dest\uninstall.ps1`""
$props = @{
    DisplayName = 'Brightness Tool'; DisplayVersion = $Version; Publisher = 'Brightness Tool'
    InstallLocation = $Dest; UninstallString = $uninst; QuietUninstallString = "$uninst -Quiet"
}
foreach ($k in $props.Keys) { Set-ItemProperty -Path $UninstKey -Name $k -Value $props[$k] }
Set-ItemProperty -Path $UninstKey -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $UninstKey -Name NoRepair -Value 1 -Type DWord

Step 'Starting Brightness Tool'
Start-Process -FilePath $Pyw -ArgumentList '-m', 'brightness_tool' -WorkingDirectory $AppDir
Write-Host "`nDone. Brightness Tool is installed and running." -ForegroundColor Green

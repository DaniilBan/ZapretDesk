# Run only in a disposable Windows x64 VM, from an elevated PowerShell.
# Never touches an existing installation. Does not start network tools.
param([Parameter(Mandatory=$true)][string]$Installer,
      [string]$PreviousInstaller = '',
      [string]$Results = "$PSScriptRoot\..\qa-results")
$ErrorActionPreference = 'Stop'
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Use an elevated PowerShell in a disposable VM.' }
$appKey = '{79B362A1-A00A-480F-994F-DC59C7A69136}_is1'
foreach ($root in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall')) {
    if (Test-Path "$root\$appKey") { throw 'Existing Zapret Desk installation found. Use a clean VM.' }
}
if (Get-Process ZapretDesk -ErrorAction SilentlyContinue) { throw 'Zapret Desk is running. Use a clean VM.' }
if (Test-Path "$env:LOCALAPPDATA\ZapretDesk") { throw 'Existing user data found. Use a clean VM/profile.' }
$Installer = (Resolve-Path $Installer).Path
if ($PreviousInstaller) { $PreviousInstaller = (Resolve-Path $PreviousInstaller).Path }
$Results = [IO.Path]::GetFullPath($Results)
New-Item -ItemType Directory -Force $Results | Out-Null
$target = Join-Path $env:TEMP ('ZapretDesk-QA-' + [guid]::NewGuid())
function Run-Checked([string]$exe, [string]$arguments) {
    $p = Start-Process -FilePath $exe -ArgumentList $arguments -PassThru
    if (-not $p.WaitForExit(180000)) { throw "Timed out: $exe. Inspect the VM before cleanup." }
    $p.Refresh()
    if ($p.ExitCode -ne 0) { throw "Exit $($p.ExitCode): $exe" }
}
function Install-Package([string]$exe, [string]$stage) {
    Run-Checked $exe "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=`"$target`" /LOG=`"$Results\$stage.log`""
    if (-not (Test-Path "$target\ZapretDesk.exe")) { throw 'Application EXE missing after installation.' }
}
try {
    if ($PreviousInstaller) { Install-Package $PreviousInstaller 'previous-install' }
    Install-Package $Installer 'install'
    Run-Checked "$target\ZapretDesk.exe" "--self-test `"$Results\first-run.json`""
    if (-not (Get-Content "$Results\first-run.json" -Raw | ConvertFrom-Json).ok) { throw 'UI self-test failed.' }
    Install-Package $Installer 'reinstall'
    Run-Checked "$target\ZapretDesk.exe" "--self-test `"$Results\after-reinstall.json`""
    if (-not (Get-Content "$Results\after-reinstall.json" -Raw | ConvertFrom-Json).ok) { throw 'Reinstall self-test failed.' }
    & "$PSScriptRoot\..\.venv\Scripts\python.exe" "$PSScriptRoot\windows_update_smoke.py" $target $Installer
    if ($LASTEXITCODE -ne 0) { throw 'Update and rollback smoke failed.' }
} finally {
    if (Test-Path "$target\unins000.exe") {
        Run-Checked "$target\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=`"$Results\uninstall.log`""
    }
}
if (Test-Path "$target\ZapretDesk.exe") { throw 'Executable remains after uninstall.' }
Write-Output 'Offline install/reinstall/uninstall smoke PASSED. Network, UAC, tray and startup still need manual QA.'

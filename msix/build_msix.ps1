# Baut aus dist\desktop_monitor das MSIX-Paket für den Microsoft Store.
#
#   powershell -ExecutionPolicy Bypass -File msix\build_msix.ps1 -ToolsDir <Ordner mit makeappx.exe und makepri.exe>
#
# Die Werkzeuge gehören zum Windows SDK oder zum NuGet-Paket Microsoft.Windows.SDK.BuildTools.
# Vorher die EXE mit PyInstaller neu bauen und die Version in AppxManifest.xml erhöhen.
# Das Paket ist unsigniert: Der Store signiert es nach der Zertifizierung.
param([Parameter(Mandatory = $true)][string]$ToolsDir)
$ErrorActionPreference = 'Stop'

$root   = Split-Path $PSScriptRoot -Parent
$app    = Join-Path $root 'dist\desktop_monitor'
$work   = Join-Path $env:TEMP ('ressourcenmonitor-msix-' + [guid]::NewGuid())
$layout = Join-Path $work 'layout'
$config = Join-Path $work 'priconfig.xml'

function Invoke-Tool([string]$Name, [string[]]$Arguments) {
    & (Join-Path $ToolsDir $Name) @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$Name ist fehlgeschlagen (Code $LASTEXITCODE)" }
}

if (-not (Test-Path "$app\desktop_monitor.exe")) { throw "EXE fehlt: $app" }
if ((Get-Item "$root\desktop_monitor.py").LastWriteTime -gt (Get-Item "$app\desktop_monitor.exe").LastWriteTime) {
    throw 'Die EXE ist älter als desktop_monitor.py. Bitte zuerst neu bauen.'
}

try {
    New-Item -ItemType Directory $layout | Out-Null
    Copy-Item "$PSScriptRoot\AppxManifest.xml" $layout
    Copy-Item "$PSScriptRoot\Assets" $layout -Recurse

    # Ressourcenindex, damit Windows die Symbole in passender Größe findet
    Invoke-Tool 'makepri.exe' @('createconfig', '/cf', $config, '/dq', 'de-DE', '/o')
    $xml = New-Object System.Xml.XmlDocument
    $xml.Load($config)
    $node = $xml.SelectSingleNode('/resources/packaging')     # nicht in Teilpakete aufteilen
    if ($node) { [void]$node.ParentNode.RemoveChild($node) }
    $xml.Save($config)
    Invoke-Tool 'makepri.exe' @('new', '/pr', $layout, '/cf', $config, '/mn', "$layout\AppxManifest.xml", '/of', "$layout\resources.pri", '/o')

    Copy-Item "$app\*" $layout -Recurse
    $manifest = New-Object System.Xml.XmlDocument
    $manifest.Load("$layout\AppxManifest.xml")
    $out = Join-Path $root ("dist\Ressourcenmonitor_{0}_x64.msix" -f $manifest.Package.Identity.Version)
    Invoke-Tool 'makeappx.exe' @('pack', '/d', $layout, '/p', $out, '/o')
    Write-Host "Fertig: $out"
}
finally {
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
}

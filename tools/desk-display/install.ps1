# Adds one virtual monitor (480x240) for the desk mascot's two screens, using the signed Virtual Display Driver
# (github.com/VirtualDrivers/Virtual-Display-Driver, release 25.7.23). Run as administrator. Undo: uninstall.ps1
param([Parameter(Mandatory)] [string] $Package)   # the unpacked VDD.Control.25.7.23.zip folder
$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'install.log'
Start-Transcript -Path $log -Force | Out-Null
try {
    $inf = Join-Path $Package 'SignedDrivers\x86\VDD\MttVDD.inf'
    $devcon = Join-Path $Package 'Dependencies\devcon.exe'
    foreach ($f in @($inf, (Join-Path $Package 'SignedDrivers\x86\VDD\mttvdd.cat'), $devcon)) {
        $s = Get-AuthenticodeSignature $f
        if ($f -like '*.inf') { continue }
        if ($s.Status -ne 'Valid') { throw "signature not valid: $f ($($s.Status))" }
        "signed ok: $f by $($s.SignerCertificate.Subject)"
    }
    if (Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains 'Root\MttVDD' }) {
        'Virtual Display Driver is already installed; only the settings are updated.'
    }
    New-Item -ItemType Directory -Force 'C:\VirtualDisplayDriver' | Out-Null
    Copy-Item (Join-Path $PSScriptRoot 'vdd_settings.xml') 'C:\VirtualDisplayDriver\vdd_settings.xml' -Force
    if (-not (Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains 'Root\MttVDD' })) {
        & $devcon install $inf 'Root\MttVDD'
        "devcon exit code: $LASTEXITCODE"
    }
    Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains 'Root\MttVDD' } |
        Format-Table -AutoSize Status, FriendlyName, InstanceId
    'DONE'
} catch { "FAILED: $_" } finally { Stop-Transcript | Out-Null }

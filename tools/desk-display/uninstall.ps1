# Removes the desk mascot's virtual monitor and its driver. Run as administrator.
$log = Join-Path $PSScriptRoot 'uninstall.log'
Start-Transcript -Path $log -Force | Out-Null
Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains 'Root\MttVDD' } | ForEach-Object {
    pnputil /remove-device $_.InstanceId
}
pnputil /enum-drivers | Select-String -Context 1,0 'mttvdd.inf' | ForEach-Object {
    $name = ($_.Context.PreContext[0] -split ':\s*')[1]
    if ($name) { pnputil /delete-driver $name /uninstall /force }
}
Remove-Item 'C:\VirtualDisplayDriver' -Recurse -Force -ErrorAction SilentlyContinue
'DONE'
Stop-Transcript | Out-Null

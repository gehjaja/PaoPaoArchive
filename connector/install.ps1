$ErrorActionPreference = 'Stop'
$profileDir = Join-Path $HOME '.dsh\profiles\desktop'
$patch = Join-Path $profileDir 'cordis.patch.yml'
if (!(Test-Path $patch)) { throw 'DSH NEXT desktop profile missing' }
# Keep the package outside the desktop package manager's pruning scope.
$target = Join-Path (Split-Path -Parent $profileDir) 'node_modules\dsh-paopao-connector'
$legacy = Join-Path $profileDir 'node_modules\dsh-paopao-connector'
New-Item -ItemType Directory -Force -Path $target | Out-Null
foreach ($file in 'package.json','client.js','index.js') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $target
    if (Test-Path (Join-Path $legacy 'package.json')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $legacy
    }
}
if (!(Select-String -LiteralPath $patch -SimpleMatch 'dsh-paopao-connector' -Quiet)) {
    Copy-Item -LiteralPath $patch -Destination "$patch.bak-paopao-$(Get-Date -Format yyyyMMddHHmmss)"
    [IO.File]::AppendAllText($patch, "`n- insert:`n    - id: paopao-connector`n      name: 'dsh-paopao-connector'`n      config: {}`n")
}
Write-Output 'Connector installed. Restart DSH NEXT.'

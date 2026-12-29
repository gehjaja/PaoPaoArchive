param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[0-9]+\.[0-9]+(?:\.[0-9]+)?$')]
    [string]$Version,
    [string]$Compiler = 'ISCC.exe',
    [ValidatePattern('^RC[1-9][0-9]*$')][string]$CandidateLabel
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$title = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'usage.txt') -Encoding UTF8 -TotalCount 1
$sourceLabel = if ($title -match ' (RC[1-9][0-9]*)$') { $Matches[1] } else { '' }
if ($sourceLabel -cne [string]$CandidateLabel) {
    throw "Select the candidate from desktop/usage.txt ($sourceLabel). Do not package a stale release ZIP."
}
$tag = if ($CandidateLabel) { "$Version-$CandidateLabel" } else { $Version }
$release = if ($CandidateLabel) { Join-Path $PSScriptRoot "candidates/$tag" } else { Join-Path $PSScriptRoot 'release' }
$zip = Join-Path $release "PaoPaoArchive-$tag-win-x64.zip"
$baseName = "PaoPaoArchive-$tag-Setup-win-x64"
$published = Join-Path $release "$baseName.exe"
$checksums = Join-Path $release 'SHA256SUMS.txt'
if ($CandidateLabel -and ((Test-Path -LiteralPath $published) -or (Test-Path -LiteralPath $checksums))) {
    throw "Candidate already frozen: $tag"
}
if (!(Test-Path -LiteralPath $zip -PathType Leaf)) {
    throw "Build or publish the portable release first: $zip"
}
$iscc = (Get-Command -Name $Compiler -CommandType Application).Source
$zipHash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash

# Use the published ZIP so the installer never packages a working archive.
$staging = Join-Path $PSScriptRoot ('.build/installer-' + [guid]::NewGuid().ToString('N'))
Expand-Archive -LiteralPath $zip -DestinationPath $staging
$package = Join-Path $staging 'PaoPaoArchive'
if (!(Test-Path -LiteralPath (Join-Path $package '_internal/frontend/dist/index.html') -PathType Leaf)) {
    throw 'The published ZIP does not contain the desktop UI.'
}

$ui = Get-Content -LiteralPath (Join-Path $package '_internal/frontend/dist/index.html') -Raw -Encoding UTF8
if (!$ui.Contains(('<meta name="archive-version" content="{0}">' -f $Version)) -or
    !$ui.Contains(('<meta name="archive-candidate" content="{0}">' -f $sourceLabel))) {
    throw 'The ZIP version or candidate does not match the requested installer.'
}
$script = Join-Path $PSScriptRoot 'installer.iss'
$defines = @('/DBundledGuide')
if ($CandidateLabel) { $defines += "/DCandidateLabel=$CandidateLabel" }
& $iscc @defines "/DReleaseVersion=$Version" "/DSourcePackage=$package" "/O$staging" "/F$baseName" $script
$installer = Join-Path $staging "$baseName.exe"
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $installer -PathType Leaf)) {
    throw "Installer compilation failed (exit code $LASTEXITCODE)."
}

if ($zipHash -ne (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash) {
    throw 'The input ZIP changed while packaging.'
}
if ($CandidateLabel) {
    Move-Item -LiteralPath $installer -Destination $published
    $lines = @(
        "$((Get-FileHash -LiteralPath $published -Algorithm SHA256).Hash)  $baseName.exe"
        "$zipHash  $([IO.Path]::GetFileName($zip))"
    )
    [IO.File]::WriteAllLines($checksums, $lines, [Text.Encoding]::ASCII)
} else {
    Move-Item -LiteralPath $installer -Destination $published -Force
}
Write-Output "Windows installer: $published"
Write-Output "SHA256: $((Get-FileHash -LiteralPath $published -Algorithm SHA256).Hash)"

param(
    [switch]$SkipFrontend,
    [switch]$SkipZip,
    [switch]$SkipGuiSmoke,
    [switch]$ZipOnly,
    [string]$CandidateVersion,
    [ValidatePattern('^RC[1-9][0-9]*$')][string]$CandidateLabel
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$testPython = Join-Path $project '.venv/Scripts/python.exe'
$build = Join-Path $PSScriptRoot '.build'
$dist = Join-Path $build 'dist'
$package = Join-Path $dist 'PaoPaoArchive'
$release = Join-Path $PSScriptRoot 'release'
$usage = Join-Path $PSScriptRoot 'usage.txt'
$usageTitle = Get-Content -LiteralPath $usage -Encoding UTF8 -TotalCount 1
if ($usageTitle -notmatch '^.+ (?<version>P?[0-9]+(?:\.[0-9]+)*) \u00b7 Windows .+$') {
    throw 'The first line of desktop/usage.txt must name the Windows release version.'
}
$sourceVersion = $Matches['version']
$sourceLabel = if ($usageTitle -match ' (RC[1-9][0-9]*)$') { $Matches[1] } else { '' }
if ($sourceLabel -cne [string]$CandidateLabel) {
    throw "Candidate label must match desktop/usage.txt ($sourceLabel). Pass -CandidateVersion $sourceVersion -CandidateLabel $sourceLabel for a candidate."
}
$version = $sourceVersion
if ($CandidateVersion) {
    if ($CandidateVersion -notmatch '^[0-9]+\.[0-9]+(?:\.[0-9]+)?$' -or $SkipZip) {
        throw 'A candidate requires a numeric release version and the portable ZIP.'
    }
    $version = $CandidateVersion
    $release = Join-Path $PSScriptRoot 'candidates'
}
$zip = Join-Path $release "PaoPaoArchive-$version-win-x64.zip"
if ($CandidateLabel) {
    if (!$CandidateVersion) { throw 'CandidateLabel requires CandidateVersion' }
    $release = Join-Path $release "$version-$CandidateLabel"
    $zip = Join-Path $release "PaoPaoArchive-$version-$CandidateLabel-win-x64.zip"
}
$published = Join-Path $release "PaoPaoArchive-$version"
$historyRoot = Join-Path $PSScriptRoot 'release-history'
if ($CandidateVersion) {
    if (Test-Path -LiteralPath $zip) {
        throw "Candidate already frozen: $zip"
    }
} else {
    $readme = Get-Content -LiteralPath (Join-Path $project 'README.md') -Encoding UTF8 -Raw
    if (!$readme.Contains("desktop/release/PaoPaoArchive-$version-Setup-win-x64.exe")) {
        throw "README.md must reference the $version Windows installer."
    }
}

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with code $LASTEXITCODE"
    }
}

function Invoke-Smoke {
    param([string]$Option, [string]$Label, [string]$CheckDirectory)
    $report = Join-Path $CheckDirectory ($Label + '.json')
    $data = Join-Path $CheckDirectory ($Label + '-data')
    $smoke = Start-Process -FilePath (Join-Path $package 'PaoPaoArchive.exe') -ArgumentList @(
        $Option, ('"{0}"' -f $report), '--data-dir', ('"{0}"' -f $data)
    ) -Wait -PassThru -WindowStyle Hidden
    if ($smoke.ExitCode -ne 0 -or !(Test-Path -LiteralPath $report -PathType Leaf)) {
        throw "$Label smoke test failed. Check $report and $data."
    }
    $result = Get-Content -LiteralPath $report -Raw | ConvertFrom-Json
    if (!$result.ok -or ($Label -eq 'webview2' -and !$result.webview2)) {
        throw "$Label smoke test reported a failure. Check $report."
    }
    Write-Output "$Label smoke test passed: $report"
}

function Move-PreviousReleases {
    $releaseRoot = (Resolve-Path -LiteralPath $release).Path
    if ($releaseRoot -ne $release -or (Get-Item -LiteralPath $releaseRoot).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unexpected release path.'
    }
    $history = Join-Path $historyRoot ((Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N'))
    $names = @([IO.Path]::GetFileName($zip))
    if (!$ZipOnly) {
        $names += @([IO.Path]::GetFileName($published),
        'PaoPaoArchive-P3', 'PaoPaoArchive-P3-win-x64.zip',
        'PaoPaoArchive', 'PaoPaoArchive-P1-win-x64.zip', 'PaoPaoArchive-P2-win-x64.zip',
        'Yog`sArchive', 'Yog`sArchive.zip')
    }
    $sources = @(
        foreach ($name in $names) {
            $path = Join-Path $releaseRoot $name
            if (!(Test-Path -LiteralPath $path)) { continue }
            $item = Get-Item -LiteralPath $path -Force
            if ((Resolve-Path -LiteralPath $path).Path -ne $path -or $item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Unexpected release item: $path"
            }
            if ($item.PSIsContainer -and (Test-Path -LiteralPath (Join-Path $path 'data'))) {
                if ($path -eq $published) { throw 'The current release contains archive data.' }
                Write-Warning "Keeping historical release with data: $path"
                continue
            }
            $path
        }
    )
    if (!$sources.Count) { return }
    New-Item -ItemType Directory -Path $history | Out-Null
    if ((Resolve-Path -LiteralPath $historyRoot).Path -ne $historyRoot -or
        (Resolve-Path -LiteralPath $history).Path -ne $history -or
        (Get-Item -LiteralPath $historyRoot).Attributes -band [IO.FileAttributes]::ReparsePoint -or
        (Get-Item -LiteralPath $history).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unexpected release history path.'
    }
    foreach ($path in $sources) { Move-Item -LiteralPath $path -Destination $history }
    Write-Output "Archived previous Windows packages: $history"
}

if ($env:OS -ne 'Windows_NT') {
    throw 'Build the Windows desktop package on x64 Windows.'
}
if ($ZipOnly -and $SkipZip) {
    throw '-ZipOnly and -SkipZip cannot be used together.'
}
if (Test-Path -LiteralPath (Join-Path $package 'data')) {
    throw 'The build directory contains an archive. Move that data directory before rebuilding.'
}
if (!$CandidateVersion -and !$ZipOnly -and (Test-Path -LiteralPath (Join-Path $published 'data'))) {
    throw 'The release directory contains an archive. Move its data directory before replacing the application.'
}
if (!(Test-Path -LiteralPath $python)) {
    Invoke-Checked 'py' @('-3.12', '-m', 'venv', (Join-Path $PSScriptRoot '.venv'))
}
Invoke-Checked $python @('-c', "import platform,struct,sys; sys.exit(0 if platform.machine().upper() in {'AMD64','X86_64'} and struct.calcsize('P') == 8 else 1)")
Invoke-Checked $python @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', (Join-Path $PSScriptRoot 'requirements.txt'))
if (!(Test-Path -LiteralPath $testPython)) {
    $testPython = $python
    Invoke-Checked $testPython @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', (Join-Path $project 'requirements-dev.txt'))
}

Push-Location -LiteralPath $project
try {
    Invoke-Checked $testPython @('-m', 'unittest', 'discover', '-s', 'tests', '-q')
    Invoke-Checked $testPython @('-m', 'unittest', 'discover', '-s', 'desktop/tests', '-q')
    Invoke-Checked 'npm.cmd' @('--prefix', 'frontend', 'test')
    if (!$SkipFrontend) {
        if (!(Test-Path -LiteralPath 'frontend/node_modules/.bin/vite.cmd')) {
            Invoke-Checked 'npm.cmd' @('--prefix', 'frontend', 'ci')
        }
        $previousVersion = $env:PAOPAO_ARCHIVE_VERSION
        $env:PAOPAO_ARCHIVE_VERSION = $version
        try {
            Invoke-Checked 'npm.cmd' @('--prefix', 'frontend', 'run', 'build')
        } finally {
            $env:PAOPAO_ARCHIVE_VERSION = $previousVersion
        }
    }
    if (!(Test-Path -LiteralPath 'frontend/dist/index.html')) {
        throw 'The frontend bundle is missing.'
    }
    $frontendIndex = Get-Content -LiteralPath 'frontend/dist/index.html' -Encoding UTF8 -Raw
    if (!$frontendIndex.Contains(('<meta name="archive-version" content="{0}">' -f $version))) {
        throw "The frontend bundle does not display version $version. Rebuild it before packaging."
    }
    if (!$frontendIndex.Contains(('<meta name="archive-candidate" content="{0}">' -f $sourceLabel))) {
        throw 'The frontend candidate marker differs from desktop/usage.txt. Rebuild before packaging.'
    }

    $previousCache = $env:PYINSTALLER_CONFIG_DIR
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $build 'cache'
    try {
        Invoke-Checked $python @('-m', 'PyInstaller', '--noconfirm', '--log-level', 'WARN', '--distpath', $dist, '--workpath',
            (Join-Path $build 'work'), (Join-Path $PSScriptRoot 'PaoPaoArchive.spec'))
    } finally {
        $env:PYINSTALLER_CONFIG_DIR = $previousCache
    }

    $bundledUsage = Join-Path $package 'README.txt'
    $bundledTitle = $usageTitle
    if ($CandidateVersion) {
        $bundledTitle = $usageTitle.Replace(" $sourceVersion ", " $version ")
        $usageText = [IO.File]::ReadAllText($usage)
        if (!$usageText.StartsWith($usageTitle, [StringComparison]::Ordinal)) {
            throw 'The portable README title changed during the build.'
        }
        [IO.File]::WriteAllText($bundledUsage, $bundledTitle + $usageText.Substring($usageTitle.Length))
    } else {
        Copy-Item -LiteralPath $usage -Destination $bundledUsage
    }
    if ((Get-Content -LiteralPath $bundledUsage -Encoding UTF8 -TotalCount 1) -cne $bundledTitle) {
        throw 'The portable README title changed during the build.'
    }
    $upgrade = Join-Path $PSScriptRoot 'UPGRADE.txt'
    Copy-Item -LiteralPath $upgrade -Destination (Join-Path $package 'UPGRADE.txt')
    $guide = Join-Path $project 'frontend/quick-start.html'
    Copy-Item -LiteralPath $guide -Destination (Join-Path $package '使用教程.html')
    $checks = Join-Path $build ('verification-' + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $checks | Out-Null
    Invoke-Smoke '--smoke-test' 'server' $checks
    if ($SkipGuiSmoke) {
        Write-Warning 'WebView2 smoke test explicitly skipped.'
    } else {
        Invoke-Smoke '--gui-smoke-test' 'webview2' $checks
    }
    if (!$SkipZip) {
        $stagedZip = Join-Path $checks ([IO.Path]::GetFileName($zip))
        Invoke-Checked $python @((Join-Path $PSScriptRoot 'package_zip.py'), $package, $stagedZip)
        Invoke-Checked $python @('-c', 'import sys, zipfile; from pathlib import Path; z=zipfile.ZipFile(sys.argv[1]); assert z.read(''PaoPaoArchive/使用教程.html'') == Path(sys.argv[2]).read_bytes(), ''ZIP tutorial mismatch''', $stagedZip, $guide)
        Invoke-Checked $python @('-c', 'import sys, zipfile; from pathlib import Path; z=zipfile.ZipFile(sys.argv[1]); bad=z.testzip(); assert bad is None, bad; assert z.read(''PaoPaoArchive/README.txt'') == Path(sys.argv[2]).read_bytes(), ''ZIP README mismatch''; assert z.read(''PaoPaoArchive/UPGRADE.txt'') == Path(sys.argv[3]).read_bytes(), ''ZIP upgrade guide mismatch''', $stagedZip, $bundledUsage, $upgrade)
    }
    New-Item -ItemType Directory -Force -Path $release | Out-Null
    if ($CandidateVersion) {
        if ((Resolve-Path -LiteralPath $release).Path -ne $release -or (Get-Item -LiteralPath $release).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Unexpected candidate output path.'
        }
        Move-Item -LiteralPath $stagedZip -Destination $zip
        Write-Output "Frozen candidate ZIP: $zip"
        Write-Output "SHA256: $((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash)"
        return
    }
    Move-PreviousReleases
    if (!$ZipOnly) {
        Copy-Item -LiteralPath $package -Destination $published -Recurse
        Write-Output "Windows executable: $(Join-Path $published 'PaoPaoArchive.exe')"
    }
    if (!$SkipZip) {
        Move-Item -LiteralPath $stagedZip -Destination $zip
        Write-Output "Portable Windows ZIP: $zip"
    }
} finally {
    Pop-Location
}


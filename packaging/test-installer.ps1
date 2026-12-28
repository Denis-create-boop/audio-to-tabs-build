# Native integration, never run on the owner's computer or a self-hosted runner.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if ($env:GITHUB_ACTIONS -ne 'true' -or
    $env:GITHUB_REPOSITORY -ne 'Denis-create-boop/audio-to-tabs-build' -or
    $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'Installer smoke is allowed only on the temporary GitHub-hosted Windows runner'
}
$setup = (Resolve-Path 'AudioToTabs-Setup-Windows-x64.exe').Path
$registry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{49C19B13-80A4-47CB-9B9B-B0DDCC0C6F18}_is1'
$desktop = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'Audio to Tabs.lnk'
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Audio to Tabs\Audio to Tabs.lnk'
$bundleExe = (Resolve-Path 'dist/AudioToTabs/AudioToTabs.exe').Path
$bundleHash = (Get-FileHash $bundleExe -Algorithm SHA256).Hash
$cache = Join-Path $env:LOCALAPPDATA 'AudioToTabs'
$knownCacheFiles = @(
    (Join-Path $cache 'bin\ffmpeg.exe'),
    (Join-Path $cache 'models\demucs\5c90dfd2-34c22ccb.th'),
    (Join-Path $cache 'models\demucs\htdemucs_6s.yaml')
)
$wsh = New-Object -ComObject WScript.Shell
function Assert-Link($path, $target) {
    if (!(Test-Path $path)) { throw "Shortcut missing: $path" }
    $link = $wsh.CreateShortcut($path)
    if ($link.TargetPath -ne $target -or $link.WorkingDirectory -ne (Split-Path -Parent $target)) {
        throw "Shortcut points at unexpected target/working directory: $path"
    }
}

# Test both task choices, including installation in a directory with spaces.
foreach ($withDesktop in @($true, $false)) {
    $target = Join-Path $env:RUNNER_TEMP "Audio to Tabs install $withDesktop"
    if ((Test-Path $target) -or (Test-Path $registry) -or
        (Test-Path $desktop) -or (Test-Path $startMenu)) {
        throw 'Expected a clean installation state before testing'
    }
    $setupLog = Join-Path $env:RUNNER_TEMP "audio-tabs-setup-$withDesktop.log"
    $arguments = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-','/LANG=english',
        "/DIR=`"$target`"","/LOG=`"$setupLog`"")
    if ($withDesktop) { $arguments += '/TASKS=desktopicon' }
    $proc = Start-Process -FilePath $setup -ArgumentList $arguments -Wait -PassThru
    if ($proc.ExitCode -ne 0) {
        if (Test-Path $setupLog) { Get-Content $setupLog -Tail 30 }
        throw "Setup failed: $($proc.ExitCode)"
    }
    $exe = Join-Path $target 'AudioToTabs.exe'
    if (!(Test-Path $exe) -or !(Test-Path $registry)) {
        throw 'Installed EXE or Apps & Features registration missing'
    }
    if ((Get-FileHash $exe -Algorithm SHA256).Hash -ne $bundleHash) {
        throw 'Installer changed the already-built executable'
    }
    $entry = Get-ItemProperty $registry
    if ($entry.DisplayName -ne 'Audio to Tabs' -or
        $entry.InstallLocation.TrimEnd('\') -ne $target) {
        throw 'Installed application location not correctly registered'
    }
    Assert-Link $startMenu $exe
    if ($withDesktop) {
        Assert-Link $desktop $exe
    } elseif (Test-Path $desktop) {
        throw 'Desktop shortcut created despite not choosing it'
    }
    foreach ($rel in @('_internal/basic_pitch/saved_models/icassp_2022/nmp.onnx',
        '_internal/guitarpro/__init__.py','THIRD_PARTY/Python-LICENSE.txt',
        'THIRD_PARTY/InnoSetup-LICENSE.txt','READ ME.txt')) {
        if (!(Test-Path (Join-Path $target $rel))) { throw "Installed content missing: $rel" }
    }

    if ($withDesktop) {
        # The real native installed bundle must pass GUI, both instrument
        # transcriptions/GP5 readback, and its frozen Demucs worker.
        $result = Join-Path $env:RUNNER_TEMP 'installed-frozen-smoke.json'
        $proc = Start-Process -FilePath $exe -WorkingDirectory $target -ArgumentList @('--frozen-smoke','--result',"`"$result`"",'--mixed') -PassThru -Wait
        if (Test-Path ($result -replace '\.json$','.log')) { Get-Content ($result -replace '\.json$','.log') }
        if (Test-Path $result) { Get-Content $result }
        if ($proc.ExitCode -ne 0 -or !(Test-Path $result)) { throw "Installed frozen smoke failed: $($proc.ExitCode)" }
        $data = Get-Content $result -Raw | ConvertFrom-Json
        if (!$data.success -or !$data.frozen -or !$data.instrument_dropdown.opened -or !$data.instrument_dropdown.bass_selected -or !$data.instrument_dropdown.popup_closed -or $data.instrument_dropdown.string_count -ne 4 -or !$data.mixed_worker.completed -or !$data.guitar.gp5_valid -or !$data.bass.gp5_valid) { throw 'Installed frozen checks not complete' }
    }

    # The runner has its actual AI dependencies in a temporary override path;
    # use harmless sentinels in the default cache to prove silent uninstall
    # (without an explicit cleanup prompt) preserves those exact files.
    foreach ($file in $knownCacheFiles) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $file) | Out-Null
        if (!(Test-Path $file)) { Set-Content -Path $file -Value 'installer-smoke-cache' -Encoding ascii }
    }
    $cacheHashes = @{}
    foreach ($file in $knownCacheFiles) { $cacheHashes[$file] = (Get-FileHash $file -Algorithm SHA256).Hash }
    $keep = Join-Path $target 'user-created-file.txt'
    Set-Content -Path $keep -Value 'must survive uninstall' -Encoding ascii
    $uninstaller = @(Get-ChildItem -LiteralPath $target -Filter 'unins*.exe' -File)
    if ($uninstaller.Count -ne 1 -or !$entry.UninstallString -or !$entry.QuietUninstallString) {
        throw 'Windows uninstall entry or uninstaller missing'
    }
    $uninstallLog = Join-Path $env:RUNNER_TEMP "audio-tabs-uninstall-$withDesktop.log"
    $proc = Start-Process -FilePath $uninstaller[0].FullName -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=`"$uninstallLog`"") -PassThru -Wait
    if ($proc.ExitCode -ne 0) {
        if (Test-Path $uninstallLog) { Get-Content $uninstallLog -Tail 30 }
        throw "Uninstall failed: $($proc.ExitCode)"
    }
    if ((Test-Path $exe) -or (Test-Path (Join-Path $target '_internal')) -or (Test-Path $registry) -or (Test-Path $desktop) -or (Test-Path $startMenu) -or !(Test-Path $keep)) {
        throw 'Uninstall failed to remove registered app/shortcuts or preserve the user file'
    }
    foreach ($file in $knownCacheFiles) {
        if (!(Test-Path $file) -or (Get-FileHash $file -Algorithm SHA256).Hash -ne $cacheHashes[$file]) {
            throw 'Silent uninstall modified the cache without permission'
        }
    }
    Write-Host "Install/uninstall verified (desktop shortcut $withDesktop; registry, cache and user-file preservation)"
    Remove-Item -LiteralPath $keep
}
Write-Host 'Native installed EXE and installer lifecycle passed.'

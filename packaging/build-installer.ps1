# Build only on the approved standard Windows runner after finalize-package.py.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$bundle = (Resolve-Path 'dist/AudioToTabs').Path
if (!(Test-Path (Join-Path $bundle 'AudioToTabs.exe')) -or
    !(Test-Path (Join-Path $bundle 'THIRD_PARTY/Python-LICENSE.txt')) -or
    !(Test-Path 'AudioToTabs-Windows-x64.zip.sha256')) {
    throw 'The verified portable bundle and license manifest are required'
}
# Pin the official immutable release and asset digest (personal/free use).
$bootstrapUri = 'https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe'
$expected = 'a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c'
$bootstrap = Join-Path $env:RUNNER_TEMP 'innosetup-6.7.4.exe'
$compilerDir = Join-Path $env:RUNNER_TEMP 'audio-tabs-inno-6.7.4'
Invoke-WebRequest -Uri $bootstrapUri -OutFile $bootstrap
if ((Get-FileHash $bootstrap -Algorithm SHA256).Hash -ne $expected) {
    throw 'Official Inno Setup binary failed its SHA256 check'
}
$process = Start-Process -FilePath $bootstrap -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-','/PORTABLE=1',"/DIR=`"$compilerDir`"") -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "Inno Setup compiler extraction failed: $($process.ExitCode)" }
$iscc = Join-Path $compilerDir 'ISCC.exe'
if (!(Test-Path $iscc)) { throw 'Official Inno Setup compiler not found' }
$license = Join-Path $compilerDir 'LICENSE.TXT'
if (!(Test-Path $license)) { throw 'Inno Setup license not found' }
Copy-Item $license (Join-Path $bundle 'THIRD_PARTY/InnoSetup-LICENSE.txt')
$version = (& python -c "from audio_to_tabs import __version__; print(__version__)").Trim()
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') {
    throw 'Invalid version in audio_to_tabs package'
}
& $iscc "/DAppVersion=$version" (Join-Path $PSScriptRoot 'AudioToTabs.iss')
if ($LASTEXITCODE -ne 0) { throw "ISCC compiler failed: $LASTEXITCODE" }
$setupName = 'AudioToTabs-Setup-Windows-x64.exe'
$setup = Get-Item $setupName
if ($setup.Length -le 10MB -or $setup.Length -ge 1900000000) {
    throw "Invalid Setup EXE size: $($setup.Length)"
}
$sha = (Get-FileHash $setup.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
"$sha  $setupName" | Set-Content -Path "$setupName.sha256" -Encoding ascii
Write-Host "$setupName $($setup.Length) bytes SHA256 $sha"

[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('\A(0|[1-9][0-9]{0,4})(\.(0|[1-9][0-9]{0,4})){2,3}\z')]
    [string] $Version,

    [string] $OutputDirectory,
    [string] $ConfigDataDirectory,
    [string] $InnoCompiler,
    [switch] $KeepStaging
)

$ErrorActionPreference = 'Stop'
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $PSScriptRoot 'output\desktop' }
foreach ($part in $Version.Split('.')) {
    if ([int]$part -gt 65535) { throw 'Each version number must be at most 65535.' }
}
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Build the installer on 64-bit Windows.' }

$configuredData = if ($ConfigDataDirectory) { $ConfigDataDirectory } else { $env:PDMS_ISO_DATA }
$configRoot = if ($configuredData) { $configuredData } else { Join-Path $PSScriptRoot 'data' }
$configDatabase = Join-Path $configRoot 'jobs.sqlite'
if ($configuredData -and -not (Test-Path -LiteralPath $configDatabase -PathType Leaf)) {
    throw "No jobs.sqlite found in the configured data directory $configRoot."
}

function Find-BuildTool([string] $Name) {
    $command = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue
    if (-not $command) { throw "Build tool not found: $Name. See the Windows packaging section in README.md." }
    return $command.Source
}

function Invoke-BuildTool([string] $Executable, [string[]] $Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$(Split-Path $Executable -Leaf) failed with exit code $LASTEXITCODE."
    }
}

function Copy-BuildTree([string] $Source, [string] $Destination, [string[]] $Excludes) {
    & robocopy.exe $Source $Destination /E /XJ /R:0 /W:0 /NJH /NJS /NDL /NFL /NP @Excludes | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "Could not copy $Source (robocopy exit code $LASTEXITCODE)." }
}

function Get-BuildDownload([string] $Name, [string] $Url, [scriptblock] $Verify) {
    $cached = Join-Path $cache $Name
    if ((Test-Path -LiteralPath $cached -PathType Leaf) -and (& $Verify $cached)) { return $cached }

    $download = Join-Path $staging $Name
    Invoke-BuildTool $curl @('-fSL', '--retry', '2', '--connect-timeout', '30', '-o', $download, $Url) | Out-Host
    if (-not (& $Verify $download)) { throw "Integrity verification failed for $Name." }
    Move-Item -LiteralPath $download -Destination $cached -Force
    return $cached
}

$npm = Find-BuildTool 'npm.cmd'
$python = Find-BuildTool 'py.exe'
$dotnet = Find-BuildTool 'dotnet.exe'
$curl = Find-BuildTool 'curl.exe'
if (-not $InnoCompiler) {
    $onPath = Get-Command ISCC.exe -CommandType Application -ErrorAction SilentlyContinue
    $InnoCompiler = @(
        $onPath.Source
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
}
if (-not $InnoCompiler -or -not (Test-Path -LiteralPath $InnoCompiler -PathType Leaf)) {
    throw 'Inno Setup 6 compiler not found. Install it or pass -InnoCompiler with the path to ISCC.exe.'
}
$InnoCompiler = (Resolve-Path -LiteralPath $InnoCompiler).ProviderPath

$buildRoot = (New-Item -ItemType Directory -Path (Join-Path $PSScriptRoot 'tmp\desktop') -Force).FullName
$cache = (New-Item -ItemType Directory -Path (Join-Path $buildRoot 'cache') -Force).FullName
$staging = (New-Item -ItemType Directory -Path (Join-Path $buildRoot ("staging-" + [Guid]::NewGuid().ToString('N')))).FullName
try {
    $payload = Join-Path $staging 'payload'
    $runtime = Join-Path $payload 'runtime'

    Write-Host '[1/4] Preparing offline runtimes'
    $pythonArchive = Get-BuildDownload 'python-3.13.15-embed-amd64.zip' `
        'https://www.python.org/ftp/python/3.13.15/python-3.13.15-embed-amd64.zip' {
            param($path)
            (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -eq 'D1F04D990AEE1253D8569E8E5104E30FA9F5FA830899F14843448872D936A2CF'
        }
    $webviewInstaller = Get-BuildDownload 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe' `
        'https://go.microsoft.com/fwlink/?linkid=2124701' {
            param($path)
            $signature = Get-AuthenticodeSignature -FilePath $path
            $signature.Status -eq 'Valid' -and $signature.SignerCertificate.Subject -match '(^|, )O=Microsoft Corporation(,|$)'
        }
    Expand-Archive -LiteralPath $pythonArchive -DestinationPath $runtime
    Copy-Item -LiteralPath $webviewInstaller -Destination $staging
    Set-Content -LiteralPath (Join-Path $runtime 'python313._pth') -Encoding Ascii -Value @(
        'python313.zip', '.', 'site-packages', '..\backend', 'import site'
    )
    Invoke-BuildTool $python @('-3.13', '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary=:all:',
        '--no-compile', '--target', (Join-Path $runtime 'site-packages'), '-r', (Join-Path $PSScriptRoot 'backend\requirements.lock.txt'))
    Copy-BuildTree (Join-Path $PSScriptRoot 'backend\app') (Join-Path $payload 'backend\app') @('/XD', '__pycache__', '/XF', '*.pyc', '*.pyo')
    Copy-BuildTree (Join-Path $PSScriptRoot 'examples') (Join-Path $payload 'examples') @()
    $embeddedPython = Join-Path $runtime 'python.exe'
    Invoke-BuildTool $embeddedPython @('-B', '-c', 'import app.desktop, app.main, fitz, numpy, pandas, sqlite3')
    if (Test-Path -LiteralPath $configDatabase -PathType Leaf) {
        Invoke-BuildTool $embeddedPython @('-B', '-X', 'utf8', '-m', 'app.services.desktop_configuration',
            (Resolve-Path -LiteralPath $configDatabase).ProviderPath, (Join-Path $payload 'configuration.sqlite'))
    } else {
        Write-Host 'Using built-in defaults because the source workspace has no database.'
    }

    Write-Host '[2/4] Building the workbench frontend'
    $frontend = Join-Path $staging 'build-frontend'
    Copy-BuildTree (Join-Path $PSScriptRoot 'frontend') $frontend @(
        '/XD', 'node_modules', 'dist', 'playwright-report', 'test-results',
        '/XF', '.env', '.env.*', '*.tsbuildinfo'
    )
    Push-Location -LiteralPath $frontend
    try {
        Invoke-BuildTool $npm @('ci', '--include=dev', '--no-audit', '--no-fund')
        Invoke-BuildTool $npm @('run', 'build', '--', '--outDir', (Join-Path $payload 'frontend\dist'))
    } finally {
        Pop-Location
    }

    Write-Host '[3/4] Building the WebView2 window'
    $desktop = New-Item -ItemType Directory -Path (Join-Path $staging 'build-desktop')
    foreach ($name in @('PDMSIsoWorkbench.csproj', 'Program.cs', 'app.manifest')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot "desktop\$name") -Destination $desktop
    }
    $hostOutput = Join-Path $staging 'host'
    Invoke-BuildTool $dotnet @('build', (Join-Path $desktop 'PDMSIsoWorkbench.csproj'), '--configuration', 'Release',
        '--output', $hostOutput, "-p:Version=$Version")

    Write-Host '[4/4] Compiling the Windows installer'
    $installerOutput = (New-Item -ItemType Directory -Path (Join-Path $staging 'installer')).FullName
    Invoke-BuildTool $InnoCompiler @('/Qp', "/O$installerOutput", "/DStagingDir=$staging",
        "/DPackageVersion=$Version", (Join-Path $PSScriptRoot 'desktop\installer.iss'))
    $output = (New-Item -ItemType Directory -Path $OutputDirectory -Force).FullName
    $installer = "PDMSIsoWorkbench-Setup-$Version.exe"
    Move-Item -LiteralPath (Join-Path $installerOutput $installer) -Destination (Join-Path $output $installer) -Force
    Write-Host "Installer: $(Join-Path $output $installer)"
} finally {
    if ($KeepStaging) {
        Write-Host "Staging: $staging"
    } else {
        $resolved = Get-Item -LiteralPath $staging -ErrorAction SilentlyContinue
        if ($resolved -and $resolved.Parent.FullName -eq $buildRoot -and $resolved.Name -match '^staging-[0-9a-f]{32}$' -and
            -not ($resolved.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Remove-Item -LiteralPath $resolved.FullName -Recurse -Force
        }
    }
}

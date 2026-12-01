param(
    [Parameter(Mandatory = $true)]
    [string]$SdkCheckout
)

$ErrorActionPreference = 'Stop'
$upstream = (Resolve-Path -LiteralPath $SdkCheckout).Path
$expected = 'd7845c073a2b9ba5ab2817ecf93d3e45ef24cd14'
$actual = git -C $upstream rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $actual -cne $expected) { throw 'Pinned SDK revision unavailable' }
$remote = git -C $upstream remote get-url origin
if ($LASTEXITCODE -ne 0 -or $remote -cnotin @(
    'https://github.com/modelcontextprotocol/python-sdk.git',
    'https://github.com/modelcontextprotocol/python-sdk'
)) { throw 'Unexpected SDK origin' }

$priorMetadata = $env:UV_DYNAMIC_VERSIONING_BYPASS
$priorCache = $env:UV_CACHE_DIR
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath '.sdk')) {
        New-Item -ItemType Directory -Path '.sdk' | Out-Null
        git -c core.autocrlf=false -C $upstream archive --format=tar --output="$PSScriptRoot/sdk-source.tar" $expected
        if ($LASTEXITCODE -ne 0) { throw 'SDK archive failed' }
        tar -xf sdk-source.tar -C .sdk
        if ($LASTEXITCODE -ne 0) { throw 'SDK extraction failed' }
    }
    python -B verify_sdk.py $upstream
    if ($LASTEXITCODE -ne 0) { throw 'SDK snapshot verification failed' }

    # The exported SDK lacks Git metadata and uses this recorded build version.
    $env:UV_DYNAMIC_VERSIONING_BYPASS = '2.3.1.dev17'
    $env:UV_CACHE_DIR = Join-Path $PSScriptRoot '.uv-cache'
    uv sync --frozen
    if ($LASTEXITCODE -ne 0) { throw 'Dependency provisioning failed' }
} finally {
    $env:UV_DYNAMIC_VERSIONING_BYPASS = $priorMetadata
    $env:UV_CACHE_DIR = $priorCache
    Pop-Location
}

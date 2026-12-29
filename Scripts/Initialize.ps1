#Requires -Version 7.0
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$context = Join-Path (Split-Path -Parent $repo) 'Context'
New-Item -ItemType Directory -Force -Path $context | Out-Null
foreach ($example in Get-ChildItem (Join-Path $repo 'Examples\Context') -Filter '*.md' -File) {
    $dest = Join-Path $context $example.Name
    if (Test-Path -LiteralPath $dest) { continue }
    [IO.File]::Copy($example.FullName, $dest, $false)
    Write-Host "Created $dest"
}
if (-not (Test-Path (Join-Path $context 'Qwen4-original.jinja'))) {
    Write-Warning 'Export the original model template first. See README.md.'
}

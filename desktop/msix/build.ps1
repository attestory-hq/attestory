# Run on Windows with the x64 Windows SDK after the Tauri release build.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$tauri = Join-Path $PSScriptRoot '../src-tauri'
$exe = Join-Path $tauri 'target/release/attestory-desktop.exe'
$version = (Get-Content -Raw (Join-Path $tauri 'tauri.conf.json') | ConvertFrom-Json).version
if ($version -notmatch '^([0-9]+)\.([0-9]+)\.([0-9]+)$') { throw "Invalid desktop version $version" }
# Store reserves the final component and requires a positive first component.
$parts = @(([int]$Matches[1] + 1), [int]$Matches[2], [int]$Matches[3], 0)
if ($parts -gt 65535) { throw "Version $version exceeds the MSIX component limit" }
$packageVersion = $parts -join '.'
$sdk = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits/10/bin'
$tool = Get-ChildItem "$sdk/10.*/x64/makeappx.exe" -File |
    Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
if (!$tool) { throw 'Install the Windows SDK with MakeAppx.exe.' }

$stage = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
$layout = Join-Path $stage 'layout'
$assets = Join-Path $layout 'Assets'
New-Item -ItemType Directory -Path $assets -Force | Out-Null
try {
    Copy-Item -LiteralPath $exe -Destination $layout
    $manifest = Get-Content -Raw (Join-Path $PSScriptRoot 'AppxManifest.xml')
    $manifest = $manifest.Replace('__PACKAGE_VERSION__', $packageVersion)
    [IO.File]::WriteAllText((Join-Path $layout 'AppxManifest.xml'), $manifest)

    Add-Type -AssemblyName System.Drawing
    $icon = [Drawing.Image]::FromFile((Resolve-Path "$tauri/icons/source.png").Path)
    try {
        foreach ($size in 44, 50, 150) {
            $file = if ($size -eq 50) { 'StoreLogo.png' } else { "Square$size.png" }
            $image = [Drawing.Bitmap]::new($icon, $size, $size)
            try { $image.Save((Join-Path $assets $file), [Drawing.Imaging.ImageFormat]::Png) }
            finally { $image.Dispose() }
        }
    } finally { $icon.Dispose() }

    $out = New-Item -ItemType Directory -Path $OutputDirectory -Force
    $package = Join-Path $out.FullName "Attestory_$($packageVersion)_x64.msix"
    & $tool.FullName pack /d $layout /p $package /o
    if ($LASTEXITCODE) { throw 'MakeAppx pack failed.' }
    $unpacked = Join-Path $stage 'unpacked'
    & $tool.FullName unpack /p $package /d $unpacked /o
    if ($LASTEXITCODE) { throw 'MakeAppx unpack failed.' }
    foreach ($file in (Get-ChildItem $layout -Recurse -File)) {
        $relative = $file.FullName.Substring($layout.Length + 1)
        if ((Get-FileHash $file.FullName).Hash -ne (Get-FileHash (Join-Path $unpacked $relative)).Hash) {
            throw "Packaged file mismatch: $relative"
        }
    }
    Get-FileHash $package
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force
}

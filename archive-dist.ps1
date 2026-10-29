# 构建完成后，把 dist\RithmPulse.exe 归档到 releases\<版本>\，附 SHA256 和对应源码快照。
# 1.0 修复 G15：同一版本号已有不同内容的归档时拒绝覆盖（请先改 VERSION.txt）；
# 源码快照只在真正归档新二进制时写，保证快照和二进制对得上。
param([switch]$Force)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $root 'dist\RithmPulse.exe'
if (-not (Test-Path $exe)) { Write-Host 'archive-dist: no dist\RithmPulse.exe'; exit 1 }

$ver = (Get-Content (Join-Path $root 'VERSION.txt') -Raw).Trim()
$sha = (Get-FileHash -Algorithm SHA256 $exe).Hash
$dir = Join-Path $root ("releases\" + $ver)
$destName = "RithmPulse-$ver.exe"
$dest = Join-Path $dir $destName

if (Test-Path $dest) {
    $oldSha = (Get-FileHash -Algorithm SHA256 $dest).Hash
    if ($oldSha -eq $sha) { Write-Host "archive-dist: $ver already archived (same SHA256)"; exit 0 }
    if (-not $Force) {
        Write-Host "archive-dist: releases\$ver already holds a different binary. Bump VERSION.txt, or rerun with -Force."
        exit 1
    }
}

New-Item -ItemType Directory -Force -Path $dir | Out-Null
Copy-Item $exe $dest -Force
@(
    "Version: $ver",
    "File: $destName",
    ("Size: " + (Get-Item $exe).Length),
    ("SHA256: " + $sha),
    ("ArchivedAt: " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
) | Set-Content -Path (Join-Path $dir 'SHA256.txt') -Encoding UTF8

$snap = Join-Path $dir 'src'
if (Test-Path $snap) { Remove-Item $snap -Recurse -Force }
New-Item -ItemType Directory -Force -Path $snap | Out-Null
Copy-Item (Join-Path $root 'src\*.py') $snap -Force
Copy-Item (Join-Path $root 'VERSION.txt'), (Join-Path $root 'CHANGELOG.md') $snap -Force
$probeSnap = Join-Path $snap 'probe'
New-Item -ItemType Directory -Force -Path $probeSnap | Out-Null
Copy-Item (Join-Path $root 'probe\LiveProbe\*.cs'), (Join-Path $root 'probe\LiveProbe\LiveProbe.csproj') $probeSnap -Force
Write-Host "archive-dist: releases\$ver\$destName  SHA256=$sha"
exit 0

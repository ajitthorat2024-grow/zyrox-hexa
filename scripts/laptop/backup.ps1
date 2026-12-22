<#
.SYNOPSIS
  Make an encrypted backup of this laptop's local state and push it to the PRIVATE backup repo.

.DESCRIPTION
  Checks Docker and gpg, clones or updates ..\hexa-backup, runs pack.py backup --push-to,
  then pack.py verify on the new archive. You type the passphrase into gpg's prompt; it is never
  stored or logged. Run from the repo root:  .\scripts\laptop\backup.ps1
  See docs/runbooks/new-laptop.md.
#>
[CmdletBinding()]
param(
    [string]$BackupRepo = 'ajitthorat2024-grow/hexa-backup',
    [string]$BackupDir = ''
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $BackupDir) { $BackupDir = Join-Path (Split-Path $repo -Parent) 'hexa-backup' }
$work = Join-Path $PSScriptRoot '.work\out'

function Stop-WithMessage([string]$text) { Write-Host "ERROR: $text" -ForegroundColor Red; exit 1 }
function Invoke-Native([string]$what, [scriptblock]$block) {
    & $block
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage "$what failed (exit $LASTEXITCODE)" }
}

Write-Host '==> Checking prerequisites'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Stop-WithMessage 'docker not found. Start Docker Desktop.' }
docker info *> $null
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Docker is not running. Start Docker Desktop and wait until it says running.' }
if (-not (Get-Command gpg -ErrorAction SilentlyContinue)) {
    $gitGpg = Join-Path $env:ProgramFiles 'Git\usr\bin'
    if (Test-Path (Join-Path $gitGpg 'gpg.exe')) { $env:Path = "$env:Path;$gitGpg" }
    else { Stop-WithMessage 'gpg not found. It ships with Git for Windows (Git\usr\bin\gpg.exe).' }
}
foreach ($tool in 'git', 'gh') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Stop-WithMessage "$tool not found" }
}
gh auth status *> $null
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Not signed in to GitHub. Run: gh auth login' }
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { $python = (Get-Command python -ErrorAction Stop).Source }

Write-Host '==> Getting the private backup repository'
if (-not (Test-Path (Join-Path $BackupDir '.git'))) {
    Invoke-Native 'clone of the backup repository' { gh repo clone $BackupRepo $BackupDir }
} else {
    git -C $BackupDir pull --ff-only 2>$null | Out-Null   # an empty repository has nothing to pull yet
}

New-Item -ItemType Directory -Force -Path $work | Out-Null
Write-Host '==> Backing up. The archive is verified BEFORE anything is pushed or older archives are removed.'
Write-Host '    gpg asks for the passphrase (not shown, not stored).'
& $python (Join-Path $PSScriptRoot 'pack.py') backup --out $work --push-to $BackupDir --repo $repo | Tee-Object -Variable packOutput
if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'backup failed (see the lines above)' }
$archiveLine = $packOutput | Where-Object { $_ -like 'ARCHIVE *' } | Select-Object -Last 1
if (-not $archiveLine) { Stop-WithMessage 'could not find the archive name' }
$archive = $archiveLine.Substring(8).Trim()

Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
Write-Host ''
Write-Host 'BACKUP OK and verified (checked before the push). It is in the private repository.' -ForegroundColor Green
Write-Host "Backup repo folder: $BackupDir"
Write-Host 'Remember: the passphrase is the only key. Keep it in your password manager.'

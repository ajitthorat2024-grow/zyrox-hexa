<#
.SYNOPSIS
  Set up a brand-new Windows 11 laptop for MailDesk AI (zyrox-platform) with one script.

.DESCRIPTION
  Safe to run again at any point (after a reboot, or after a failure): every step first checks
  whether it is already done. Nothing is changed with -Check or -WhatIf; they only report what is
  missing.

  Run in PowerShell (not as administrator):
      powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
  It can be downloaded on its own (gh, browser or raw URL). See docs/runbooks/new-laptop.md.

.PARAMETER Check
  Only report what is installed and what is missing.
.PARAMETER RepoDir
  Where the code goes. Default: C:\Users\<you>\zyrox-platform
.PARAMETER Archive
  Path of the backup archive to restore. Default: ask, newest first.
.PARAMETER NoRestore
  Skip restoring data (a clean empty setup instead).
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$Check,
    [string]$RepoDir = (Join-Path $HOME 'zyrox-platform'),
    [string]$Branch = 'develop',
    [string]$Archive = '',
    [switch]$NoRestore
)
$ErrorActionPreference = 'Stop'
$PublicRepo = 'ajitthorat2024-grow/zyrox-hexa'
$BackupRepo = 'ajitthorat2024-grow/hexa-backup'
$BackupDir = Join-Path (Split-Path $RepoDir -Parent) 'hexa-backup'
$DefaultModels = @('qwen3:4b-instruct', 'bge-m3:latest')
$dry = $Check -or $WhatIfPreference
$script:missing = New-Object System.Collections.Generic.List[string]

function Write-Step([string]$text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Write-Ok([string]$text) { Write-Host "    OK       $text" -ForegroundColor Green }
function Write-Missing([string]$text) { Write-Host "    MISSING  $text" -ForegroundColor Yellow; $script:missing.Add($text) }
function Write-Info([string]$text) { Write-Host "    $text" }
function Stop-Here([string]$text, [int]$code = 1) {
    Write-Host "`nSTOPPED: $text" -ForegroundColor Red
    Write-Host 'Fix the point above, then run this script again. It continues where it stopped.'
    exit $code
}
function Test-Command([string]$name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }
function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user"
    $gitBin = Join-Path $env:ProgramFiles 'Git\usr\bin'
    if ((Test-Path $gitBin) -and ($env:Path -notlike "*$gitBin*")) { $env:Path += ";$gitBin" }
}
# Finds a real Python 3.12. The Microsoft Store "python" stub prints an error and opens the Store,
# so every probe runs in try/catch with errors not terminating (Windows PowerShell 5.1 safe).
function Get-Python312 {
    foreach ($candidate in @(@('py', '-3.12'), @('python'))) {
        $old = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $exe = $candidate[0]
            if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
            $extra = @($candidate | Select-Object -Skip 1)
            $text = (& $exe @extra --version 2>&1 | Out-String)
            if ($LASTEXITCODE -eq 0 -and $text -match 'Python 3\.12') { return [pscustomobject]@{ Exe = $exe; Args = $extra } }
        } catch { } finally { $ErrorActionPreference = $old }
    }
    return $null
}
function Invoke-Native([string]$what, [scriptblock]$block) {
    & $block
    if ($LASTEXITCODE -ne 0) { Stop-Here "$what failed (exit code $LASTEXITCODE)." }
}

# ---- 1. Tools -------------------------------------------------------------------------------
Write-Step '1. Tools (winget)'
Update-SessionPath
$tools = @(
    @{ Name = 'Git'; Cmd = 'git'; Id = 'Git.Git'; Required = $true },
    @{ Name = 'GitHub CLI'; Cmd = 'gh'; Id = 'GitHub.cli'; Required = $true },
    @{ Name = 'Python 3.12'; Cmd = 'python'; Id = 'Python.Python.3.12'; Required = $true },
    @{ Name = 'uv'; Cmd = 'uv'; Id = 'astral-sh.uv'; Required = $true },
    @{ Name = 'Node.js LTS'; Cmd = 'node'; Id = 'OpenJS.NodeJS.LTS'; Required = $true },
    @{ Name = 'Docker Desktop'; Cmd = 'docker'; Id = 'Docker.DockerDesktop'; Required = $true },
    @{ Name = 'Ollama'; Cmd = 'ollama'; Id = 'Ollama.Ollama'; Required = $true },
    @{ Name = 'VS Code (optional)'; Cmd = 'code'; Id = 'Microsoft.VisualStudioCode'; Required = $false }
)
$installedNow = @()
foreach ($tool in $tools) {
    $present = if ($tool.Cmd -eq 'python') { [bool](Get-Python312) } else { Test-Command $tool.Cmd }
    if ($present) { Write-Ok $tool.Name; continue }
    if (-not $tool.Required) { Write-Info "optional, not installed: $($tool.Name)"; if ($dry) { continue } }
    if ($dry) { Write-Missing $tool.Name; continue }
    if (-not (Test-Command 'winget')) { Stop-Here 'winget is missing. Update "App Installer" from the Microsoft Store.' }
    if ($PSCmdlet.ShouldProcess($tool.Name, 'winget install')) {
        Write-Info "installing $($tool.Name) ..."
        winget install --id $tool.Id -e --source winget --accept-package-agreements --accept-source-agreements
        $installedNow += $tool.Name
        Update-SessionPath
    }
}
if ($installedNow -contains 'Docker Desktop') {
    Stop-Here ('Docker Desktop was just installed. Restart Windows now (it needs WSL2 and a restart), open Docker ' +
        "Desktop once, accept the licence and wait until it says 'running', then run this script again.") 3
}
if (Test-Command 'pnpm') { Write-Ok 'pnpm' }
elseif ($dry) { Write-Missing 'pnpm' }
elseif (Test-Command 'npm') {
    Write-Info 'installing pnpm 10 ...'
    npm install -g pnpm@10
    Update-SessionPath
}
if (-not $dry) {
    $needed = @('git', 'gh', 'uv', 'node', 'docker', 'ollama') | Where-Object { -not (Test-Command $_) }
    if (-not (Get-Python312)) { $needed = @($needed) + 'python 3.12' }
    if ($needed) {
        Stop-Here ("These are installed but not visible yet: $($needed -join ', '). Close this window, open a new " +
            'PowerShell, and run the script again (Windows needs a new session to see them).') 2
    }
}

# ---- 2. Docker ------------------------------------------------------------------------------
Write-Step '2. Docker Desktop and WSL2'
$dockerUp = $false
if (Test-Command 'docker') {
    docker info *> $null
    $dockerUp = ($LASTEXITCODE -eq 0)
}
if ($dockerUp) { Write-Ok 'Docker engine is running' }
elseif ($dry) { Write-Missing 'Docker engine not running (or Docker not installed)' }
else {
    $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (Test-Path $desktop) { Start-Process $desktop; Write-Info 'starting Docker Desktop, waiting up to 3 minutes ...' }
    for ($i = 0; $i -lt 36 -and -not $dockerUp; $i++) {
        Start-Sleep -Seconds 5
        docker info *> $null
        $dockerUp = ($LASTEXITCODE -eq 0)
    }
    if (-not $dockerUp) {
        Stop-Here ("Docker is not running. First start of Docker Desktop needs you: accept the licence, let it turn on " +
            "WSL2 (it may ask to restart Windows). After the restart open Docker Desktop, wait until it says 'running', " +
            'then run this script again.') 3
    }
    Write-Ok 'Docker engine is running'
}

# ---- 3. GitHub sign-in ----------------------------------------------------------------------
Write-Step '3. GitHub sign-in'
$signedIn = $false
if (Test-Command 'gh') { gh auth status *> $null; $signedIn = ($LASTEXITCODE -eq 0) }
if ($signedIn) { Write-Ok 'signed in to GitHub' }
elseif ($dry) { Write-Missing 'GitHub sign-in (gh auth login)' }
else {
    Write-Info 'A browser opens for GitHub sign-in. Choose HTTPS and "Login with a web browser".'
    gh auth login --hostname github.com --git-protocol https --web
    if ($LASTEXITCODE -ne 0) {
        Stop-Here 'GitHub sign-in did not finish. Try again with: gh auth login. See docs/runbooks/new-laptop.md ("if gh login fails").'
    }
}
if (-not $dry) { gh auth setup-git }

# ---- 4. Repositories ------------------------------------------------------------------------
Write-Step '4. Code and private backup repository'
if (Test-Path (Join-Path $RepoDir '.git')) { Write-Ok "code is at $RepoDir" }
elseif ($dry) { Write-Missing "code folder $RepoDir" }
else {
    Invoke-Native 'clone of the code repository' { gh repo clone $PublicRepo $RepoDir -- --branch $Branch }
}
if (Test-Path (Join-Path $BackupDir '.git')) {
    Write-Ok "backup repository is at $BackupDir"
    if (-not $dry) {
        $oldPref = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        git -C $BackupDir pull --ff-only 2>&1 | Out-Null    # newest archives; an empty repository has nothing to pull
        $ErrorActionPreference = $oldPref
    }
}
elseif ($dry) { Write-Missing "backup repository folder $BackupDir" }
else {
    Invoke-Native 'clone of the private backup repository' { gh repo clone $BackupRepo $BackupDir }
}
if ($dry -and -not (Test-Path (Join-Path $RepoDir '.git'))) {
    Write-Step 'Remaining steps need the code folder'
    Write-Info 'restore data, uv sync, pnpm install, ollama pull, docker compose up, alembic upgrade head, test database'
    if ($missing.Count -gt 0) { Write-Host "`n$($missing.Count) item(s) missing. Run without -Check to set them up." -ForegroundColor Yellow; exit 1 }
    exit 0
}
$pyFound = Get-Python312
if ($pyFound) { $python = $pyFound.Exe; $pyArgs = @($pyFound.Args) }
elseif ($dry) { $python = 'python'; $pyArgs = @() }
else { Stop-Here 'Python 3.12 was not found. Open a new PowerShell window and run this script again.' 2 }
$pack = Join-Path $RepoDir 'scripts\laptop\pack.py'

# ---- 5. Restore data ------------------------------------------------------------------------
Write-Step '5. Restore data from the encrypted archive'
$models = $DefaultModels
$archives = @()
if (Test-Path $BackupDir) {
    $archives = @(Get-ChildItem -Path $BackupDir -File |
        Where-Object { $_.Name -match '^zyrox-backup-.*\.tar\.gz\.gpg(\.part001)?$' } |
        Sort-Object Name -Descending)
}
if ($NoRestore) { Write-Info 'skipped (-NoRestore)' }
elseif (-not $Archive -and $archives.Count -eq 0) { Write-Missing 'no backup archive found in the backup repository' }
elseif ($dry) { Write-Info "would restore: $(if ($Archive) { $Archive } else { $archives[0].Name }) (newest by default)" }
else {
    if (-not $Archive) {
        for ($i = 0; $i -lt $archives.Count; $i++) { Write-Info "[$i] $($archives[$i].Name)" }
        $pickIndex = 0
        $pick = Read-Host 'Which archive? Press Enter for the newest [0]'
        if ($pick) {
            if (($pick -notmatch '^\d+$') -or ([int]$pick -ge $archives.Count)) {
                Stop-Here "'$pick' is not one of the numbers listed (0 to $($archives.Count - 1))."
            }
            $pickIndex = [int]$pick
        }
        $Archive = $archives[$pickIndex].FullName
    }
    Write-Info 'gpg will ask for the backup passphrase. It is not shown or stored.'
    & $python @pyArgs $pack restore $Archive --repo $RepoDir | Tee-Object -Variable packOutput
    if ($LASTEXITCODE -ne 0) { Stop-Here 'restore failed (see the lines above). Nothing is half-applied that a re-run cannot fix.' }
    $line = $packOutput | Where-Object { $_ -like 'OLLAMA_MODELS *' } | Select-Object -Last 1
    if ($line -and $line.Substring(14).Trim()) { $models = $line.Substring(14).Trim().Split(',') }
}
$envFile = Join-Path $RepoDir '.env'
if (-not (Test-Path $envFile)) {
    if ($dry) { Write-Missing '.env (a restore brings it back; without a restore it is made from .env.example)' }
    else {
        Copy-Item (Join-Path $RepoDir '.env.example') $envFile
        Write-Info '.env created from .env.example (no restore). Run: uv run python -m scripts.observability_setup'
    }
}

# ---- 6. Packages ----------------------------------------------------------------------------
Write-Step '6. Python and dashboard packages'
if ($dry) { Write-Info 'would run: uv sync; pnpm install --frozen-lockfile (apps/dashboard)' }
else {
    Push-Location $RepoDir
    try {
        Invoke-Native 'uv sync' { uv sync }
        Invoke-Native 'pnpm install' { pnpm --dir apps/dashboard install --frozen-lockfile }
    } finally { Pop-Location }
}

# ---- 7. Models ------------------------------------------------------------------------------
Write-Step '7. AI models (Ollama)'
if ($dry) { Write-Info "would pull: $($models -join ', ')" }
else {
    ollama list *> $null
    if ($LASTEXITCODE -ne 0) {
        Start-Process ollama -ArgumentList 'serve' -WindowStyle Hidden
        Start-Sleep -Seconds 5
    }
    foreach ($model in $models) {
        Write-Info "pulling $model (the first time is a large download) ..."
        Invoke-Native "ollama pull $model" { ollama pull $model }
    }
}

# ---- 8. Services and database ---------------------------------------------------------------
Write-Step '8. Services, migrations, test database'
if ($dry) { Write-Info 'would run: docker compose up -d --wait; alembic upgrade head; scripts.test_db' }
else {
    Push-Location $RepoDir
    try {
        Invoke-Native 'docker compose up' { docker compose up -d --wait }
        Invoke-Native 'alembic upgrade head' { uv run alembic upgrade head }
        Invoke-Native 'test database' { uv run python -m scripts.test_db }
    } finally { Pop-Location }
}

# ---- 9. Smoke check and how to start --------------------------------------------------------
Write-Step '9. Smoke check'
if ($dry) { Write-Info 'would start the API briefly on port 8765 and call /healthz' }
else {
    Push-Location $RepoDir
    $api = $null
    try {
        $api = Start-Process uv -ArgumentList 'run', 'uvicorn', 'apps.api.main:app', '--port', '8765' -WindowStyle Hidden -PassThru
        $healthy = $false
        for ($i = 0; $i -lt 30 -and -not $healthy; $i++) {
            Start-Sleep -Seconds 2
            try { $healthy = ((Invoke-RestMethod 'http://127.0.0.1:8765/healthz').status -eq 'ok') } catch { $healthy = $false }
        }
        if ($healthy) { Write-Ok 'API /healthz answers ok' } else { Write-Host '    API did not answer; start it by hand (below) and read its output.' -ForegroundColor Yellow }
    } finally {
        if ($api) { taskkill /PID $api.Id /T /F *> $null }
        Pop-Location
    }
    docker compose --project-directory $RepoDir ps --format '{{.Name}} {{.Status}}'
}

Write-Step 'Done'
if ($dry) {
    if ($missing.Count -gt 0) {
        Write-Host "$($missing.Count) item(s) missing. Run without -Check to set them up." -ForegroundColor Yellow
        exit 1
    }
    Write-Host 'Nothing is missing.' -ForegroundColor Green
    exit 0
}
@"

Start the app (three terminals, from $RepoDir):

  API        uv run uvicorn apps.api.main:app --reload --port 8000
  Worker     .venv\Scripts\python.exe -m apps.worker
  Dashboard  cd apps\dashboard; `$env:NEXT_PUBLIC_API_MOCKING='off'; pnpm dev

Open http://localhost:3000. Health: http://127.0.0.1:8000/healthz
Run the tests: uv run pytest tests/unit -q
"@ | Write-Host

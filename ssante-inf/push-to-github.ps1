# SSANTE INF — build and push the fork copy to GitHub
#
#   $env:GH_TOKEN = "github_pat_..."     # optional if Git Credential Manager already works
#   .\push-to-github.ps1
#
# The script downloads justvoiden/IV, applies the SSANTE INF patch, adds the
# program and workflow, then commits and pushes to jenaissant1e/ssante.
# The token is passed to git on the command line only; the stored remote is
# always the plain HTTPS URL.

[CmdletBinding()]
param(
  [string]$Repo = "https://github.com/jenaissant1e/ssante.git",
  [string]$Upstream = "https://github.com/justvoiden/IV.git",
  [string]$WorkDir = (Join-Path $PSScriptRoot "build\SSANTE-INF"),
  [string]$Token = $env:GH_TOKEN,
  [switch]$Force,
  [switch]$BuildProgram,
  [switch]$NoPush
)

# Native exes (git, tar) write progress and status to stderr. Under
# $ErrorActionPreference = "Stop" PowerShell 5.1 wraps each stderr line as an
# ErrorRecord and halts the script mid-clone. Every & git call below checks
# $LASTEXITCODE itself, so "Continue" is safe here.
$ErrorActionPreference = "Continue"

function Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }
function Fail([string]$Text) { throw $Text }

function Resolve-Python {
  if (Get-Command py -ErrorAction SilentlyContinue) { return "py" }
  if (Get-Command python -ErrorAction SilentlyContinue) { return "python" }
  Fail "Python 3.9+ not found. Install Python, or run the patch on a machine that has it."
}

$Python = Resolve-Python
function Invoke-Python([string[]]$Arguments) {
  if ($Python -eq "py") { & py -3 @Arguments } else { & python @Arguments }
  if ($LASTEXITCODE -ne 0) { Fail "python failed: $($Arguments -join ' ')" }
}

Step "preflight"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Fail "git not found. Install Git for Windows: https://git-scm.com/download/win"
}
if (-not (Get-Command tar -ErrorAction SilentlyContinue)) {
  Fail "tar not found. Windows 10/11 ships tar.exe; add it to PATH."
}
$PatchScript = @(
  (Join-Path $PSScriptRoot "fork\patch_ssante_inf.py"),
  (Join-Path $PSScriptRoot "patch_ssante_inf.py")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $PatchScript) {
  Fail "patch_ssante_inf.py not found beside this script or in fork\."
}

if ($Token) { $env:GIT_TERMINAL_PROMPT = "0" }
$AuthRepo = if ($Token) { $Repo -replace '^https://', "https://x-access-token:$Token@" } else { $Repo }

Step "reachability: $Repo"
$refs = & git ls-remote --heads $AuthRepo
if ($LASTEXITCODE -ne 0) {
  Fail "cannot reach the destination. Check the repo name, token scope (Contents + Workflows write), and token expiry."
}
$hasContent = [bool](($refs | Where-Object { $_ -match '\S' }) | Select-Object -First 1)
if ($hasContent) {
  Write-Host "destination has commits; existing history is kept"
} else {
  Write-Host "destination is empty; a fresh history is created"
}

Step "work tree: $WorkDir"
if (Test-Path $WorkDir) {
  if (-not $Force) {
    Fail "WorkDir already exists. Re-run with -Force to replace it, or set -WorkDir to another path."
  }
  Remove-Item -Recurse -Force $WorkDir
}
New-Item -ItemType Directory -Force -Path (Split-Path $WorkDir) | Out-Null

if ($hasContent) {
  & git clone --depth 1 $AuthRepo $WorkDir
  if ($LASTEXITCODE -ne 0) { Fail "git clone of the destination failed" }
  & git -C $WorkDir remote set-url origin $Repo
} else {
  & git clone --depth 1 $Upstream $WorkDir
  if ($LASTEXITCODE -ne 0) { Fail "git clone of justvoiden/IV failed" }
  Remove-Item -Recurse -Force (Join-Path $WorkDir ".git")
}

if ($hasContent) {
  Step "overlay a clean upstream snapshot"
  $stage = Join-Path $env:TEMP "ssante-inf-upstream"
  $archive = "$stage.tar.gz"
  if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
  if (Test-Path $archive) { Remove-Item -Force $archive }
  Invoke-WebRequest -Uri "https://codeload.github.com/justvoiden/IV/tar.gz/refs/heads/main" -OutFile $archive
  New-Item -ItemType Directory -Force -Path $stage | Out-Null
  & tar -xzf $archive -C $stage
  if ($LASTEXITCODE -ne 0) { Fail "tar extraction failed" }
  & robocopy (Join-Path $stage "IV-main") $WorkDir /E /XD .git /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) { Fail "robocopy overlay failed" }
  Remove-Item -Recurse -Force $stage
  Remove-Item -Force $archive
}

Step "apply SSANTE INF patch"
$service = Join-Path $WorkDir "packages\server\src\egress-service.ts"
if (-not (Test-Path $service)) { Fail "not an OpenCode checkout: $WorkDir" }
$already = (Get-Content -Raw $service) -match "SSANTE INF binary not found"
if ($already) {
  Write-Host "patch already present; skipping"
} else {
  Invoke-Python @($PatchScript, $WorkDir)
}

Step "add the SSANTE INF program and workflow"
$programSrc = Join-Path $PSScriptRoot "program"
$programDst = Join-Path $WorkDir "ssante-inf\program"
if (-not (Test-Path $programSrc)) { Fail "program folder missing: $programSrc" }
& robocopy $programSrc $programDst /E /XD __pycache__ build dist /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Fail "robocopy of the program failed" }

$forkDst = Join-Path $WorkDir "ssante-inf\fork"
New-Item -ItemType Directory -Force -Path $forkDst | Out-Null
Copy-Item $PatchScript $forkDst -Force
if (Test-Path (Join-Path $PSScriptRoot "README.md")) {
  Copy-Item (Join-Path $PSScriptRoot "README.md") (Join-Path $WorkDir "ssante-inf\README.md") -Force
}
if (Test-Path (Join-Path $PSScriptRoot "push-to-github.ps1")) {
  Copy-Item (Join-Path $PSScriptRoot "push-to-github.ps1") (Join-Path $WorkDir "ssante-inf\push-to-github.ps1") -Force
}

$workflowSrc = @(
  (Join-Path $PSScriptRoot ".github\workflows\build.yml"),
  (Join-Path $PSScriptRoot "..\.github\workflows\ssante-inf.yml")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
$workflowDst = Join-Path $WorkDir ".github\workflows\ssante-inf.yml"
if ($workflowSrc) {
  New-Item -ItemType Directory -Force -Path (Split-Path $workflowDst) | Out-Null
  if ((Resolve-Path $workflowSrc).Path -ne $workflowDst) {
    Copy-Item $workflowSrc $workflowDst -Force
  }
} else {
  Write-Host "workflow template not found; the repo keeps its existing .github/workflows."
}

if ($BuildProgram) {
  Step "build ssanteinf.exe"
  & (Join-Path $programSrc "build.ps1")
  if ($LASTEXITCODE -ne 0) { Fail "SSANTE INF build failed" }
}
$exe = Join-Path $programSrc "dist\ssanteinf.exe"
if (Test-Path $exe) {
  Step "bundle ssanteinf.exe into the desktop resources"
  $bundle = Join-Path $WorkDir "packages\desktop\resources\network\ssanteinf"
  New-Item -ItemType Directory -Force -Path $bundle | Out-Null
  Copy-Item $exe (Join-Path $bundle "ssanteinf.exe") -Force
} else {
  Write-Host "ssanteinf.exe not built; run -BuildProgram or program\build.ps1 before packaging the desktop app."
}

Step "commit"
Push-Location $WorkDir
try {
  $email = (& git config user.email) 2>$null
  $name = (& git config user.name) 2>$null
  if (-not $email) { & git config user.email "ssante-inf@users.noreply.github.com" }
  if (-not $name) { & git config user.name "SSANTE INF" }

  & git add -A
  $status = & git status --porcelain
  if ($status) {
    & git commit -m "SSANTE INF: rotating exits, IPVanish, smart tunneling, limit-shield rotation"
    if ($LASTEXITCODE -ne 0) { Fail "commit failed" }
  } else {
    Write-Host "nothing to commit"
  }
  & git branch -M main

  if (-not $NoPush) {
    Step "push"
    & git push $AuthRepo "HEAD:main"
    if ($LASTEXITCODE -ne 0) { Fail "push failed" }
    Write-Host "pushed to $Repo"
  } else {
    Write-Host "-NoPush set; commit is local at $WorkDir"
  }
} finally {
  Pop-Location
}

Write-Host "`nDone." -ForegroundColor Green
Write-Host "Repo:   $Repo"
Write-Host "Local:  $WorkDir"
if ($Token) {
  Write-Host "Revoke the token after this push: GitHub -> Settings -> Developer settings -> Fine-grained tokens." -ForegroundColor Yellow
}

# The adoption preview. It reads OCI and writes a plan file; it does not apply,
# import or write state. Terraform's output is kept in a log for review.
param([string]$Config)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$cfg = Get-AdoptionSettings $Config
Assert-NoOverrides

if (-not (Test-Path (Join-Path $cfg.terraform_dir 'imports.tf'))) { throw 'imports.tf is missing.' }
if (-not $cfg.oci_key_file) { throw 'No key_file in the OCI configuration profile.' }
if (Test-Path $cfg.plan) { throw "A plan file already exists: $($cfg.plan)" }
New-Item -ItemType Directory -Force $cfg.production_store | Out-Null

$secure = Read-Host 'OCI API key passphrase' -AsSecureString
Invoke-WithPassphrase $secure $cfg.oci_key_file {
    Invoke-Adoption run-logged --log $cfg.preview_log terraform "-chdir=$($cfg.terraform_dir)" plan -input=false -no-color "-out=$($cfg.plan)"
}
$planExit = $LASTEXITCODE
if ($planExit -ne 0) {
    # Terraform writes a plan file even when planning fails. This run made it
    # (an existing one is refused above), and it would block the next preview.
    if (Test-Path $cfg.plan) { Remove-Item $cfg.plan }
    throw "terraform plan failed (exit $planExit). No plan was kept. See $($cfg.preview_log)"
}

Invoke-Adoption check-plan $cfg.plan --allow-import
$checkExit = $LASTEXITCODE
"checker exit code: $checkExit (0 accepted, 1 rejected, 2 unusable)"
if ($checkExit -ne 0) {
    # Keep it for review under another name, and give no hash to approve.
    $rejected = "$($cfg.production_store)/rejected-$(Get-Date -Format yyyyMMddTHHmmss).tfplan"
    Move-Item $cfg.plan $rejected
    throw "The plan was rejected and must not be applied. Kept for review as $rejected"
}
"plan saved: $($cfg.plan)"
"plan SHA-256: $((Get-FileHash $cfg.plan -Algorithm SHA256).Hash)"

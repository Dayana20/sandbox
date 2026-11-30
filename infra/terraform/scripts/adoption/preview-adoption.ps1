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
if ($LASTEXITCODE -ne 0) { throw "terraform plan failed (exit $LASTEXITCODE). See $($cfg.preview_log)" }

Invoke-Adoption check-plan $cfg.plan --allow-import
"checker exit code: $LASTEXITCODE (0 accepted, 1 rejected, 2 unusable)"
"plan saved: $($cfg.plan)"
"plan SHA-256: $((Get-FileHash $cfg.plan -Algorithm SHA256).Hash)"

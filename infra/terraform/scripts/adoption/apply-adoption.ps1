# The approved production import. THIS WRITES TERRAFORM STATE.
# Run it only with explicit approval, after every gate in the runbook
# (docs/HW3-M2-ADOPTION-RUNBOOK.md). It applies one saved plan that must hold
# six imports and no change, so no OCI resource is modified.
#
#   apply-adoption.ps1 -ReviewedSha256 <hash the reviewer signed off> [-CheckOnly]
#
# -CheckOnly runs the gates and stops: no passphrase, no apply, nothing written.
param(
    [Parameter(Mandatory = $true)][string]$ReviewedSha256,
    [int]$MaxPlanAgeHours = 24,
    [switch]$CheckOnly,
    [string]$Config
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$cfg = Get-AdoptionSettings $Config

function Stop-Here([string]$why) { throw "ABORT: $why" }

function Assert-Gates {
    Assert-NoOverrides
    Invoke-Adoption preflight --reviewed-sha256 $ReviewedSha256 --max-plan-age-hours $MaxPlanAgeHours
    if ($LASTEXITCODE -ne 0) { Stop-Here 'Preflight failed; nothing was applied. If only the inventory is old, run check-oci.ps1 again.' }
    Invoke-Adoption check-plan $cfg.plan --allow-import
    if ($LASTEXITCODE -ne 0) { Stop-Here "The safety checker returned $LASTEXITCODE; nothing was applied." }
}

$stamp  = Get-Date -Format 'yyyyMMddTHHmmss'
$log    = "$($cfg.production_store)/adopt-apply-$stamp.log"
$backup = "$($cfg.state_backups)/production-$stamp.tfstate"
$chdir  = "-chdir=$($cfg.terraform_dir)"

Write-Host '== Gates'
Assert-Gates
if ($CheckOnly) { Write-Host "`nCHECK ONLY: all gates passed. Nothing was applied."; return }

Write-Host "`nThis writes Terraform state for six existing resources. It cannot be started twice."
if ((Read-Host 'Type IMPORT 6 to continue') -cne 'IMPORT 6') { Stop-Here 'Not confirmed; nothing was applied.' }
if (-not $cfg.oci_key_file) { Stop-Here 'No key_file in the OCI configuration profile; nothing was applied.' }
$secure = Read-Host 'OCI API key passphrase' -AsSecureString

# Terraform saves state even when an apply fails, so a mistyped passphrase must
# be found before the apply, with a read-only call.
Invoke-WithPassphrase $secure $cfg.oci_key_file {
    & oci iam region list --profile $cfg.oci_profile | Out-Null
}
if ($LASTEXITCODE -ne 0) { Stop-Here 'OCI authentication failed (wrong passphrase?); nothing was applied.' }

Write-Host "`n== Gates again, immediately before the apply"
Assert-Gates
New-Item -ItemType Directory -Force $cfg.state_backups | Out-Null

Write-Host "`n== Apply (the saved plan only)"
Invoke-WithPassphrase $secure $cfg.oci_key_file {
    Invoke-Adoption run-logged --log $log terraform $chdir apply -input=false -no-color $cfg.plan
}
$applyExit = $LASTEXITCODE

# Whatever happened, keep a copy of whatever Terraform saved.
$errored = Join-Path $cfg.terraform_dir 'errored.tfstate'
if (Test-Path $errored) {
    Copy-Item $errored "$($cfg.state_backups)/errored-$stamp.tfstate"
    Stop-Here "Terraform could not save state and wrote $errored (copied to the backups). Do not delete it or retry. See the runbook, 'Recovery'."
}
if (Test-Path $cfg.state) {
    Invoke-Adoption backup-state $backup
    if ($LASTEXITCODE -ne 0) { Stop-Here "State backup failed. Copy $($cfg.state) by hand before doing anything else." }
}
if ($applyExit -ne 0) { Stop-Here "terraform apply failed (exit $applyExit). Do not retry. See the runbook, 'Recovery'. Log: $log" }
if (-not (Test-Path $cfg.state)) { Stop-Here "The apply reported success but there is no state file at $($cfg.state). Run nothing else." }
if (-not (Select-String -Path $log -SimpleMatch 'Resources: 6 imported, 0 added, 0 changed, 0 destroyed.' -Quiet)) {
    Stop-Here "The apply summary is not '6 imported, 0 added, 0 changed, 0 destroyed'. Log: $log"
}

Write-Host "`n== State verification"
Invoke-Adoption state --plan $cfg.plan
if ($LASTEXITCODE -ne 0) { Stop-Here 'The state does not hold the six intended resources as planned. See the runbook, "Recovery".' }

# Keep the applied import blocks and plan with the state, out of the repository.
Move-Item (Join-Path $cfg.terraform_dir 'imports.tf') $cfg.applied_imports
Move-Item $cfg.plan "$($cfg.state_backups)/adopt-applied-$stamp.tfplan"

Write-Host "`n== Fresh plan, strict check (must show no change)"
Invoke-WithPassphrase $secure $cfg.oci_key_file {
    & terraform $chdir plan -input=false -no-color "-out=$($cfg.verify_plan)"
}
if ($LASTEXITCODE -ne 0) { Stop-Here 'The verification plan failed. The state is imported; apply nothing.' }
Invoke-Adoption check-plan $cfg.verify_plan
if ($LASTEXITCODE -ne 0) { Stop-Here "Strict check returned $LASTEXITCODE. Do NOT apply verify.tfplan. Keep it for review." }
Remove-Item $cfg.verify_plan

Write-Host "`nIMPORT VERIFIED. Now run the post-import health checks in the runbook."

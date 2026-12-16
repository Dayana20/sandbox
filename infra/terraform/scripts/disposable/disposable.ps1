# The only supported way to create or destroy a disposable environment. Run it
# from your own window: it asks for the OCI API key passphrase once.
#
#   disposable.ps1 -Action plan                             # checks and a saved plan; creates nothing
#   disposable.ps1 -Action apply -ApprovedSha256 <hash>     # creates exactly that plan, then verifies
#   disposable.ps1 -Action verify                           # repeat the verification of a new, empty host
#   disposable.ps1 -Action verify -State deployed           # verify a host with a release deployed on it
#   disposable.ps1 -Action destroy-plan                     # a saved teardown plan; destroys nothing
#   disposable.ps1 -Action destroy -ApprovedSha256 <hash>   # destroys exactly that plan
#
# Each environment has its own folder in the local store: state, Terraform data,
# plans, SSH key and logs. Nothing here uses production's folder or state.
param(
    [Parameter(Mandatory = $true)][ValidateSet('plan', 'apply', 'verify', 'destroy-plan', 'destroy')][string]$Action,
    [string]$Name = 'm2-lab',
    [string]$ApprovedSha256,
    [string]$SourceIp,
    [string]$Owner,
    [int]$Days = 7,
    [string]$Image,
    [string]$Config,
    # verify only. bootstrap: a freshly provisioned VM (nothing deployed; what `apply` checks). deployed: the VM
    # with a release on it. The state is named, never guessed: a deployed host must not pass as an empty one.
    [ValidateSet('bootstrap', 'deployed')][string]$State = 'bootstrap',
    # verify -State deployed: the sanitized evidence file that names the expected release.
    [string]$ReleaseEvidence
)

$ErrorActionPreference = 'Stop'
if ($State -ne 'bootstrap' -and $Action -ne 'verify') { throw "ABORT: -State applies to -Action verify only (apply always checks the new, empty host)" }
$here = $PSScriptRoot
. (Join-Path $here '..\adoption\common.ps1')
$cfg = Get-AdoptionSettings $Config
$checks = Join-Path $here 'disposable_checks.py'

function Stop-Here([string]$why) { throw "ABORT: $why" }
function Invoke-Disposable { & python -I $checks @script:ConfigArgs --name $Name @args }
function Assert-Step([string]$why) { if ($LASTEXITCODE -ne 0) { Stop-Here $why } }
# Exit 1 is a judged result (no room). Anything else means it was not checked.
function Assert-Capacity([string]$noRoom) {
    if ($LASTEXITCODE -eq 1) { Stop-Here $noRoom }
    Assert-Step 'The capacity and cost check COULD NOT RUN (see the ERROR above). This is not a capacity result. Nothing was planned or applied.'
}

Assert-NoOverrides
if (-not $cfg.oci_key_file) { Stop-Here 'No key_file in the OCI configuration profile.' }
$json = Invoke-Disposable paths
Assert-Step 'The environment is not isolated; nothing was done.'
$paths = ($json -join "`n") | ConvertFrom-Json
$chdir = "-chdir=$($paths.config_dir)"
$stamp = Get-Date -Format 'yyyyMMddTHHmmss'
$backendArg = "-backend-config=path=$($paths.state)"

function Read-Passphrase { Read-Host 'OCI API key passphrase' -AsSecureString }

# Every OCI and Terraform call happens here, with this environment's own
# Terraform data folder and the passphrase present only while it runs.
function Invoke-Session([securestring]$Secure, [scriptblock]$Body) {
    try {
        $env:TF_DATA_DIR = $paths.data
        Invoke-WithPassphrase $Secure $cfg.oci_key_file {
            & oci iam region list --profile $cfg.oci_profile | Out-Null
            Assert-Step 'OCI authentication failed (wrong passphrase?); nothing was done.'
            & $Body
        }
    }
    finally { Remove-Item Env:TF_DATA_DIR -ErrorAction SilentlyContinue }
}

function Initialize-Backend {
    & terraform $chdir init -reconfigure -input=false -no-color -lockfile=readonly $backendArg
    Assert-Step 'terraform init failed; nothing was done.'
}

function New-Plan([string]$kind, [string]$file, [string[]]$extra) {
    if (Test-Path $file) { Move-Item $file "$($paths.logs)/superseded-$stamp.tfplan" }
    $log = "$($paths.logs)/$kind-plan-$stamp.log"
    Invoke-Adoption run-logged --log $log terraform $chdir plan @extra -input=false -no-color "-var-file=$($paths.variables)" "-out=$file"
    if ($LASTEXITCODE -ne 0) {
        Remove-Item $file -ErrorAction SilentlyContinue
        Stop-Here "terraform plan failed. Log: $log"
    }
    Invoke-Disposable review --kind $kind
    if ($LASTEXITCODE -ne 0) {
        if (Test-Path $file) { Move-Item $file "$($paths.logs)/rejected-$stamp.tfplan" }
        Stop-Here 'The plan was REJECTED and set aside. Apply nothing.'
    }
}

function Invoke-SavedPlan([string]$kind, [string]$file) {
    Invoke-Disposable gate --kind $kind --approved-sha256 $ApprovedSha256
    Assert-Step 'A gate failed immediately before the apply; nothing was applied.'
    $log = "$($paths.logs)/$kind-apply-$stamp.log"
    Invoke-Adoption run-logged --log $log terraform $chdir apply -input=false -no-color $file
    $code = $LASTEXITCODE
    # A saved plan is used once, whatever happened.
    Move-Item $file "$($paths.logs)/used-$kind-$stamp.tfplan"
    if (Test-Path (Join-Path $paths.config_dir 'errored.tfstate')) {
        Stop-Here "Terraform could not save state and wrote errored.tfstate in $($paths.config_dir). Keep it; see the runbook."
    }
    if (Test-Path $paths.state) { Copy-Item $paths.state "$($paths.logs)/state-after-$kind-$stamp.tfstate" }
    if ($code -ne 0) { Stop-Here "terraform apply failed (exit $code). Some resources may exist: see the runbook. Log: $log" }
}

function Invoke-Verification {
    $failed = @()
    foreach ($step in 'verify-state', 'verify-cloud', 'verify-host') {
        Write-Host "`n== $step ($State)"
        if ($step -eq 'verify-host') {
            $more = @('--state', $State)
            if ($State -eq 'deployed') {
                if (-not $ReleaseEvidence) {
                    $ReleaseEvidence = Join-Path $here '..\..\..\..\docs\evidence\phase1-disposable-deployment.json'
                }
                if (-not (Test-Path -LiteralPath $ReleaseEvidence)) { Stop-Here "no release evidence at $ReleaseEvidence" }
                $more += @('--release-evidence', (Resolve-Path -LiteralPath $ReleaseEvidence).Path)
            }
            Invoke-Disposable $step @more
        } else {
            Invoke-Disposable $step
        }
        if ($LASTEXITCODE -ne 0) { $failed += $step }
    }
    Invoke-Disposable evidence
    if ($LASTEXITCODE -ne 0) { $failed += 'evidence' }
    if ($failed.Count) { Stop-Here "Verification FAILED: $($failed -join ', '). The environment exists. See $($paths.root)." }
    Write-Host "`nENVIRONMENT VERIFIED: dsa-$Name"
}

switch ($Action) {
    'plan' {
        if (-not $SourceIp) {
            # Asks a public echo service which address this machine uses.
            $SourceIp = (Invoke-RestMethod -Uri 'https://checkip.amazonaws.com' -TimeoutSec 20).Trim()
        }
        if (-not $Owner) { $Owner = (& git config user.name) }
        $more = @('--source-ip', $SourceIp, '--owner', $Owner, '--days', $Days)
        if ($Image) { $more += @('--image', $Image) }
        Invoke-Disposable prepare @more
        Assert-Step 'Preparation failed; nothing was done.'
        $secure = Read-Passphrase
        Invoke-Session $secure {
            Write-Host "`n== Capacity, allowance and cost (read-only)"
            Invoke-Disposable capacity
            Assert-Capacity 'No free capacity (see the FAIL lines). Nothing was planned. Do not choose a paid option without approval.'
            Write-Host "`n== Plan"
            Initialize-Backend
            New-Plan 'create' $paths.create_plan @()
        }
        Write-Host "`nNothing was created. After approval:  -Action apply -ApprovedSha256 <hash above>"
    }
    'apply' {
        if (-not $ApprovedSha256) { Stop-Here 'Give -ApprovedSha256, the hash that was approved.' }
        Invoke-Disposable gate --kind create --approved-sha256 $ApprovedSha256
        Assert-Step 'A gate failed; nothing was applied.'
        Write-Host "`nThis CREATES cloud resources for dsa-$Name."
        if ((Read-Host "Type CREATE $Name to continue") -cne "CREATE $Name") { Stop-Here 'Not confirmed; nothing was applied.' }
        $secure = Read-Passphrase
        Invoke-Session $secure {
            Write-Host "`n== Capacity again"
            Invoke-Disposable capacity
            Assert-Capacity 'Capacity changed; nothing was applied.'
            Invoke-SavedPlan 'create' $paths.create_plan
            Invoke-Verification
        }
    }
    'verify' {
        $secure = Read-Passphrase
        Invoke-Session $secure { Invoke-Verification }
    }
    'destroy-plan' {
        if (-not (Test-Path $paths.state)) { Stop-Here "There is no state for dsa-$Name." }
        $secure = Read-Passphrase
        Invoke-Session $secure {
            Initialize-Backend
            New-Plan 'destroy' $paths.destroy_plan @('-destroy')
        }
        Write-Host "`nNothing was destroyed. To destroy:  -Action destroy -ApprovedSha256 <hash above>"
    }
    'destroy' {
        if (-not $ApprovedSha256) { Stop-Here 'Give -ApprovedSha256, the hash of the reviewed teardown plan.' }
        Invoke-Disposable gate --kind destroy --approved-sha256 $ApprovedSha256
        Assert-Step 'A gate failed; nothing was destroyed.'
        Write-Host "This DESTROYS dsa-$Name, including its disk."
        if ((Read-Host "Type DESTROY $Name to continue") -cne "DESTROY $Name") { Stop-Here 'Not confirmed; nothing was destroyed.' }
        $secure = Read-Passphrase
        Invoke-Session $secure {
            Invoke-SavedPlan 'destroy' $paths.destroy_plan
            Invoke-Disposable verify-destroyed
            Assert-Step 'Something may remain. Check the console.'
        }
        Write-Host "`nTEARDOWN VERIFIED: dsa-$Name"
    }
}

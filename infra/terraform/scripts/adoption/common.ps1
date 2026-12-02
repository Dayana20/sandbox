# Shared by the adoption scripts. Dot-source it; it does nothing by itself.

function Get-AdoptionSettings([string]$Config) {
    $script:AdoptionPy = Join-Path $PSScriptRoot 'adoption_checks.py'
    $script:ConfigArgs = @()
    if ($Config) { $script:ConfigArgs = @('--config', $Config) }
    $json = & python -I $script:AdoptionPy @script:ConfigArgs config
    if ($LASTEXITCODE -ne 0) { throw 'The adoption configuration is not usable.' }
    ($json -join "`n") | ConvertFrom-Json
}

function Invoke-Adoption { & python -I $script:AdoptionPy @script:ConfigArgs @args }

# Variables that would change what Terraform or the provider does, or log secrets.
function Get-OverrideVariables {
    Get-ChildItem Env: | Where-Object {
        # TF_HOME_OVERRIDE changes which ~/.oci/config the provider reads, and
        # TF_REATTACH_PROVIDERS which provider process Terraform talks to.
        $_.Name -match '^(TF_LOG|TF_CLI_ARGS|TF_CLI_CONFIG_FILE|TF_VAR_|TF_WORKSPACE|TF_DATA_DIR|TF_HOME_OVERRIDE|TF_REATTACH_PROVIDERS|CLIENT_HOST_OVERRIDES)' -or
        $_.Name -match '^OCI_(?!CLI_)' -or
        $_.Name -match '^OCI_CLI_(CONFIG_FILE|ENDPOINT|AUTH|PROFILE|REGION|RC_FILE|USER|TENANCY|FINGERPRINT|KEY_FILE|KEY_CONTENT|SECURITY_TOKEN_FILE)'
    } | ForEach-Object { $_.Name }
}

function Assert-NoOverrides {
    $found = @(Get-OverrideVariables)
    if ($found.Count) { throw "Unset these variables first: $($found -join ', ')" }
}

# The passphrase is in the environment only while $Action runs. It is never
# written to disk or passed as an argument.
function Invoke-WithPassphrase([securestring]$Secure, [string]$KeyFile, [scriptblock]$Action) {
    try {
        $env:OCI_private_key_password = [System.Net.NetworkCredential]::new('', $Secure).Password
        $env:OCI_private_key_path = $KeyFile
        $env:OCI_CLI_PASSPHRASE = $env:OCI_private_key_password
        & $Action
    }
    finally {
        Remove-Item Env:OCI_private_key_password, Env:OCI_private_key_path, Env:OCI_CLI_PASSPHRASE -ErrorAction SilentlyContinue
    }
}

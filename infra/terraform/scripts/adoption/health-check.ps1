# Public health checks, run from a machine that is not the VM. GET and HEAD only.
#
#   health-check.ps1 -Label pre               # before the import
#   health-check.ps1 -Label post              # after: also compares with "pre"
#   health-check.ps1 -Label pre -User <login> # adds the logged-in provider check
#
# curl asks for the login password itself; it is not stored.
param(
    [Parameter(Mandatory = $true)][ValidateSet('pre', 'post')][string]$Label,
    [string]$User,
    [string]$Config
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$cfg = Get-AdoptionSettings $Config
$ip = $cfg.public_ip
$out = $cfg.health
New-Item -ItemType Directory -Force $out | Out-Null

$script:results = @()
$script:failed = 0
function Test-Url([string]$name, [string]$want, [string[]]$extra, [string]$url) {
    # Certificate verification stays on. 000 means no HTTP answer at all.
    $code = & curl.exe -s -o NUL -w '%{http_code}' --connect-timeout 5 --max-time 20 @extra $url
    $ok = $code -eq $want
    if (-not $ok) { $script:failed++ }
    if ($name -notlike '*(logged in)*') { $script:results += "$name=$code" }
    '{0}  {1,-40} got {2}, want {3}' -f $(if ($ok) { 'ok  ' } else { 'FAIL' }), $name, $code, $want
}

Test-Url 'GET /'                            '200' @()     "https://$ip/"
Test-Url 'HEAD /'                           '200' @('-I') "https://$ip/"
Test-Url 'GET /health'                      '200' @()     "https://$ip/health"
Test-Url 'HEAD /health'                     '200' @('-I') "https://$ip/health"
Test-Url 'GET /docs'                        '200' @()     "https://$ip/docs"
Test-Url 'GET /openapi.json'                '200' @()     "https://$ip/openapi.json"
Test-Url 'GET /health/provider (no login)'  '401' @()     "https://$ip/health/provider"
Test-Url 'HEAD /health/provider (no login)' '401' @('-I') "https://$ip/health/provider"
Test-Url 'GET /files (no login)'            '401' @()     "https://$ip/files"
Test-Url 'http redirects to https'          '301' @()     "http://$ip/health"
Test-Url 'port 8000 closed to the internet' '000' @()     "http://${ip}:8000/health"
if ($User) { Test-Url 'GET /health/provider (logged in)' '200' @('-u', $User) "https://$ip/health/provider" }

# The served certificate's end date, with whichever openssl is available.
$openssl = (Get-Command openssl.exe -ErrorAction SilentlyContinue).Source
if (-not $openssl) {
    $git = (Get-Command git.exe -ErrorAction SilentlyContinue).Source
    if ($git) { $openssl = Join-Path (Split-Path (Split-Path $git)) 'mingw64\bin\openssl.exe' }
}
if ($openssl -and (Test-Path $openssl)) {
    $end = cmd /c "echo.| `"$openssl`" s_client -connect ${ip}:443 2>nul | `"$openssl`" x509 -noout -enddate"
    "served certificate: $end"
    $script:results += "certificate $end"
}
else { 'served certificate: NOT CHECKED (no openssl found)' }

$script:results | Set-Content -Encoding utf8 (Join-Path $out "$Label.txt")
if ($Label -eq 'post') {
    $pre = Join-Path $out 'pre.txt'
    if (-not (Test-Path $pre)) { 'FAIL  there is no pre-import run to compare with'; $script:failed++ }
    else {
        $diff = Compare-Object (Get-Content $pre) (Get-Content (Join-Path $out 'post.txt'))
        if ($diff) { 'DIFFERENT from the pre-import run:'; $diff | Format-Table -AutoSize | Out-String; $script:failed++ }
        else { 'same results as the pre-import run' }
    }
}
"failures: $($script:failed)"
exit $(if ($script:failed) { 1 } else { 0 })

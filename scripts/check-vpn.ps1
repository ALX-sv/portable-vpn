# Run on Windows PowerShell from YOUR NETWORK, after disabling any other VPN.
# Example: .\scripts\check-vpn.ps1 -Server 1.2.3.4 -SocksPort 10808 -ExpectedExitIP 1.2.3.4
param(
  [Parameter(Mandatory=$true)][string]$Server,
  [int]$XrayPort = 443,
  [int]$MieruPort = 10443,
  [string]$NaiveDomain = "",
  [int]$NaivePort = 8443,
  [int]$SocksPort = 0,
  [string]$ExpectedExitIP = ""
)
$ErrorActionPreference = 'Stop'
$failed = $false
function Check-Tcp([string]$Remote, [int]$Port) {
  $client = [System.Net.Sockets.TcpClient]::new()
  try {
    $result = $client.BeginConnect($Remote, $Port, $null, $null)
    if (-not $result.AsyncWaitHandle.WaitOne(5000)) { throw 'timeout after 5 seconds' }
    $client.EndConnect($result)
    Write-Host "[PASS] TCP $Remote`:$Port reachable"
  } catch {
    Write-Host "[FAIL] TCP $Remote`:$Port unreachable: $_"
    $script:failed = $true
  } finally { $client.Close() }
}
Check-Tcp $Server $XrayPort
Check-Tcp $Server $MieruPort
if ($NaiveDomain) {
  Check-Tcp $NaiveDomain $NaivePort
  $url = "https://$NaiveDomain`:$NaivePort/"
  Write-Host "Checking Naive TLS certificate at $url (not a full proxy auth test)"
  $result = & curl.exe --silent --show-error --location --output NUL --write-out "%{http_code}" --connect-timeout 7 --max-time 15 $url
  if ($LASTEXITCODE -ne 0) {
    Write-Host '[FAIL] Naive HTTPS/TLS request failed'
    $failed = $true
  } else {
    Write-Host "[PASS] Naive HTTPS/TLS accepted (HTTP $result); client proxy handshake still needed"
  }
}
if ($SocksPort -gt 0) {
  Write-Host "Checking real HTTPS traffic via LOCAL SOCKS5 127.0.0.1:$SocksPort"
  $output = & curl.exe --silent --show-error --fail --ipv4 --connect-timeout 7 --max-time 20 --proxy "socks5h://127.0.0.1:$SocksPort" https://api.ipify.org
  if ($LASTEXITCODE -ne 0 -or -not $output) {
    Write-Host '[FAIL] No response through the proxy (verify client is running)'
    $failed = $true
  } else {
    Write-Host "[PASS] Proxy HTTPS exit IP: $output"
    if ($ExpectedExitIP -and $output.Trim() -ne $ExpectedExitIP) {
      Write-Host "[WARN] Exit IP differs from expected $ExpectedExitIP (could be another proxy or VPS NAT)"
    }
  }
} else {
  Write-Host '[WARN] No SOCKS5 proxy test. Supply -SocksPort AFTER connecting with the client.'
}
if ($failed) { exit 1 } else { Write-Host '[OK] Completed. TCP alone does not prove VPN login.' }

[CmdletBinding()]
param(
    [Parameter(Mandatory)][ipaddress]$Servidor,
    [ValidateRange(1024,65535)][int]$Puerto = 3445,
    [string]$CA,
    [string]$Version
)
$ErrorActionPreference = 'Stop'
$bytes = $Servidor.GetAddressBytes()
if ($bytes.Length -ne 4 -or -not ($bytes[0] -eq 10 -or
    ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31) -or
    ($bytes[0] -eq 192 -and $bytes[1] -eq 168))) {
    throw 'Use la IPv4 privada del servidor de la practica.'
}
if (@(Get-NetIPAddress -AddressFamily IPv4).IPAddress -contains $Servidor.IPAddressToString) {
    throw 'Ejecute esta prueba desde el segundo equipo de la LAN.'
}
if (-not $Version) {
    $versionFile = Join-Path $PSScriptRoot 'version.txt'
    if (Test-Path -LiteralPath $versionFile) { $Version = (Get-Content -Raw -LiteralPath $versionFile).Trim() }
}
if ($Version -notmatch '^[a-f0-9]{7,40}$') { throw 'Indique el SHA desplegado con -Version.' }
if (-not $CA) { $CA = Join-Path $PSScriptRoot 'ca.crt' }
$cert = (Resolve-Path -LiteralPath $CA).Path
$base = 'https://' + $Servidor.IPAddressToString + ':' + $Puerto
$runId = [guid]::NewGuid().ToString('N')
$calls = @()
foreach ($path in @('/api/taxonomy','/api/screens/explore','/internal/vod/content-removals','/actuator/health','/metrics','/api/unknown')) {
    $requestId = 'a1-lan-' + $runId + '-' + $calls.Count
    $response = & curl.exe --silent --show-error --ssl-revoke-best-effort --noproxy '*' --cacert $cert --max-time 8 --header "X-Request-ID: $requestId" --write-out '\n%{http_code}' ($base + $path)
    if ($LASTEXITCODE -ne 0) { throw "Fallo TLS o de conectividad en $path. Confirme la IP, la CA y el acceso LAN." }
    $lines = @($response)
    $code = [int]$lines[-1]
    $data = if ($lines.Count -gt 1) { $lines[0..($lines.Count-2)] -join [Environment]::NewLine } else { "" }
    $passed = $false
    if ($code -eq 404 -and $data) { $passed = ($data | ConvertFrom-Json).requestId -eq "proxy" }
    if ($path -eq '/api/taxonomy' -or $path -eq '/api/screens/explore') {
        $passed = $false
        if ($code -eq 200) {
            $json = $data | ConvertFrom-Json
            if ($path -eq '/api/taxonomy') { $passed = $json.PSObject.Properties.Name -contains 'categories' }
            else {
                $passed = $json.meta.partial -eq $false -and $json.meta.requestId -eq $requestId -and
                    $json.discovery.status -eq 'AVAILABLE' -and @('AVAILABLE','EMPTY') -contains $json.vods.status
            }
        }
    }
    $calls += [pscustomobject]@{ ruta = $path; http = $code; cumple = $passed; requestId = $requestId }
}
$ports = foreach ($p in @(8081,8085,8080,8098,8095,8097)) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $pending = $tcp.BeginConnect($Servidor,$p,$null,$null)
        $connected = $false
        if ($pending.AsyncWaitHandle.WaitOne(1500)) { $tcp.EndConnect($pending); $connected = $tcp.Connected }
    } catch [System.Net.Sockets.SocketException] { $connected = $false }
    finally { $tcp.Close() }
    [pscustomobject]@{ puerto = $p; conectado = $connected }
}
$result = [ordered]@{ sha = $Version; utc = [DateTime]::UtcNow.ToString('o'); cliente = 'Windows / LAN fisica';
    ca_sha256 = (Get-FileHash -LiteralPath $cert -Algorithm SHA256).Hash; solicitudes = $calls; tcp = @($ports) }
$file = Join-Path $PSScriptRoot ("resultado-lan-" + $runId + ".json")
$result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $file -Encoding UTF8
$calls | Format-Table ruta,http,cumple
$ports | Format-Table puerto,conectado
Write-Host "Evidencia: $file"
if (@($calls | Where-Object { -not $_.cumple }).Count -or @($ports | Where-Object conectado).Count) { exit 1 }

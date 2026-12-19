[CmdletBinding()]
param(
    [Parameter(Mandatory)][ipaddress]$Servidor,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$Sha,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$HuellaCA,
    [Parameter(Mandatory)][ValidateSet(1, 2)][int]$Replicas,
    [ValidateRange(1, 9)][int]$Repeticion = 1,
    [ValidateRange(1, 12)][int[]]$Tasas = @(8,12),
    [string]$CA = (Join-Path $PSScriptRoot 'ca.crt'),
    [string]$Salida = (Join-Path $PSScriptRoot 'resultados'),
    [switch]$ConfianzaTemporal
)
$ErrorActionPreference = 'Stop'
$ip = $Servidor.GetAddressBytes()
if ($ip.Length -ne 4 -or -not ($ip[0] -eq 10 -or
        ($ip[0] -eq 172 -and $ip[1] -ge 16 -and $ip[1] -le 31) -or
        ($ip[0] -eq 192 -and $ip[1] -eq 168))) {
    throw 'Indica la IPv4 privada del PC que ejecuta Vault TV.'
}
if (@(Get-NetIPAddress -AddressFamily IPv4).IPAddress -contains $Servidor.IPAddressToString) {
    throw 'Ejecuta el generador desde el segundo PC.'
}
if (@($Tasas | Select-Object -Unique).Count -ne $Tasas.Count) { throw 'Las tasas deben ser distintas.' }

$engine = (Get-Command k6.exe -CommandType Application).Source
$k6Version = (& $engine version | Select-Object -First 1)
$caFile = (Resolve-Path -LiteralPath $CA).Path
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $caFile).Hash -ne $HuellaCA) {
    throw 'La huella SHA-256 de la CA difiere de la entregada por el PC1.'
}
$origin = 'https://' + $Servidor.IPAddressToString + ':3445'
$preId = 'a1pre-' + [guid]::NewGuid().ToString('N')
$curlArgs = @('--silent','--show-error','--fail','--ssl-revoke-best-effort','--noproxy','*',
              '--cacert',$caFile,'--max-time','8','--header',"X-Request-ID: $preId","$origin/api/screens/explore")
$check = & curl.exe @curlArgs
if ($LASTEXITCODE -ne 0) { throw 'Falló la comprobación HTTPS. Revisa IP, puerto 3445, firewall y certificado del PC1.' }
$publicView = ($check -join ' ' | ConvertFrom-Json)
if ($publicView.meta.partial -isnot [bool] -or $publicView.meta.partial -or $publicView.meta.requestId -ne $preId -or
    $publicView.discovery.status -ne 'AVAILABLE' -or $publicView.vods.status -notin @('AVAILABLE','EMPTY') -or
    $publicView.discovery.data.streams.items -isnot [array] -or $publicView.vods.data.items -isnot [array]) {
    throw 'Explorar debe responder de forma completa y devolver el mismo requestId antes de medir.'
}

$publicView.discovery.data.streams.PSObject.Properties.Remove('generatedAtUtc')
$dataset = [ordered]@{ discovery = $publicView.discovery; vods = $publicView.vods }
$datasetBytes = [Text.Encoding]::UTF8.GetBytes(($dataset | ConvertTo-Json -Depth 24 -Compress))
$hash = [Security.Cryptography.SHA256]::Create()
try {
    $datasetHash = [BitConverter]::ToString($hash.ComputeHash($datasetBytes)).Replace('-', '').ToLowerInvariant()
} finally {
    $hash.Dispose()
}
$logDir = (New-Item -ItemType Directory -Force -Path $Salida).FullName
$work = Join-Path ([IO.Path]::GetTempPath()) ('a1-k6-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$config = Join-Path $work 'config.json'
$summary = Join-Path $work 'k6.json'
$console = Join-Path $work 'k6.log'
'{}' | Set-Content -LiteralPath $config -Encoding Ascii
$caInstalled = $null
$saved = @{}
$envNames = @(
    (Get-ChildItem Env: | Where-Object {
        $_.Name -match '^(K6_|A1_)' -or $_.Name -match '^(HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NO_PROXY)$'
    }).Name
    'A1_TASA'
    'A1_SEGUNDOS'
    'A1_ID'
    'A1_ORIGEN'
    'A1_RESULTADO'
) | Where-Object { $_ } | Select-Object -Unique

function Invoke-Explore([int]$Rate, [int]$Seconds, [string]$RunId) {
    foreach ($file in @($summary,$console)) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
    $env:A1_TASA = [string]$Rate
    $env:A1_SEGUNDOS = [string]$Seconds
    $env:A1_ID = $RunId
    $env:A1_ORIGEN = $origin
    $env:A1_RESULTADO = $summary
    & $engine run --quiet --no-usage-report --config $config --console-output $console (Join-Path $PSScriptRoot 'explorar.js') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "k6 terminó con código $LASTEXITCODE en $RunId." }
    Get-Content -Raw -LiteralPath $summary | ConvertFrom-Json
}

try {
    foreach ($name in $envNames) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $pem = [IO.File]::ReadAllText($caFile)
    if ($pem -notmatch '\A\s*-----BEGIN CERTIFICATE-----\s*([A-Za-z0-9+/=\s]+?)\s*-----END CERTIFICATE-----\s*\z') {
        throw 'La CA debe contener un único certificado PEM público.'
    }
    $der = [Convert]::FromBase64String($Matches[1])
    $caCert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($der)
    $certPath = "Cert:\CurrentUser\Root\$($caCert.Thumbprint)"
    if (-not (Test-Path -LiteralPath $certPath)) {
        if (-not $ConfianzaTemporal) {
            throw 'Para usar esta CA con k6 en Windows, repite con -ConfianzaTemporal.'
        }
        $store = [System.Security.Cryptography.X509Certificates.X509Store]::new('Root', 'CurrentUser')
        try {
            $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
            $store.Add($caCert)
            $caInstalled = $certPath
        } finally {
            $store.Close()
        }
        Write-Host "CA temporal del usuario: $certPath"
    }
    Write-Host "Calentamiento de 20 s a 3 req/s en $origin."
    $warmup = Invoke-Explore 3 20 ('a1warm-' + [guid]::NewGuid().ToString('N'))
    if ($warmup.completas -lt 1 -or $warmup.parciales -gt 0 -or $warmup.invalidas -gt 0 -or $warmup.descartadas -gt 0) {
        throw 'El calentamiento falló. Revisa la confianza TLS de k6 y la salud de los proveedores.'
    }
    foreach ($rate in $Tasas) {
        Write-Host "Pausa de 65 s y medición a $rate req/s durante 60 s."
        Start-Sleep -Seconds 65
        $id = "a1k6-g${Replicas}-t${rate}-r${Repeticion}-" + [guid]::NewGuid().ToString('N').Substring(0,12)
        $started = [DateTime]::UtcNow
        $result = Invoke-Explore $rate 60 $id
        $partialIds = @(
            if (Test-Path -LiteralPath $console) {
                foreach ($line in (Get-Content -LiteralPath $console)) {
                    if ($line -match "\bA1_PARTIAL (${id}-[0-9]+-[0-9]+) (discovery|vod|ambos|otra)\b") {
                        [ordered]@{ id = $Matches[1]; seccion = $Matches[2] }
                    }
                }
            }
        )
        $record = [ordered]@{
            formato = 1; id = $id; sha = $Sha.ToLowerInvariant(); origen = $origin
            huella_ca = $HuellaCA.ToUpperInvariant(); k6 = $k6Version; replicas = $Replicas
            fixture_sha256 = $datasetHash
            repeticion = $Repeticion; tasa_ofrecida = $rate; ventana_s = 60
            inicio_utc = $started.ToString('o'); fin_utc = [DateTime]::UtcNow.ToString('o')
            metricas = $result; parciales = $partialIds
        }
        $savedFile = Join-Path $logDir "$id.json"
        $record | ConvertTo-Json -Depth 7 | Set-Content -LiteralPath $savedFile -Encoding UTF8
        Write-Host "$($result.completas)/$($result.solicitudes) completas. Evidencia: $savedFile"
        if ($partialIds.Count -ne $result.parciales) {
            Write-Warning 'Hay parciales sin ID registrado. La correlación de esta corrida es incompleta.'
        }
    }
} finally {
    try {
        if ($caInstalled -and (Test-Path -LiteralPath $caInstalled)) { Remove-Item -LiteralPath $caInstalled }
    } finally {
        foreach ($name in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
        }
        foreach ($file in @($config,$summary,$console)) {
            if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
        }
        if (@(Get-ChildItem -LiteralPath $work -Force).Count -eq 0) { Remove-Item -LiteralPath $work }
    }
}

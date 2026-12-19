# Kit de k6 para A1 en dos PC

El piloto compara una y dos instancias de API Gateway en el perfil integrado. El PC1 sirve Vault TV y guarda las métricas de los contenedores. El PC2 genera carga desde la LAN. Se mide `GET /api/screens/explore` por HTTPS y se conservan WAF, Caddy, cuotas e identidad TLS. Consul permanece activo y la caché de Catálogo queda apagada durante A1.

[Descargar el kit ZIP](kit-k6-lan.zip) · [Evidencia en 9442289](../../p4-validacion/resultados/9442289/) · [Protocolo y línea base de A1](../README.md)

## Preparar PC1

Usa Ubuntu WSL o Linux, Python 3.12+, OpenSSL y Docker Compose con la integración de Docker Desktop habilitada si estás en Windows. Extrae el kit fuera del checkout de pruebas. Fija el SHA acordado en ambos equipos. Este ejemplo reproduce la referencia integrada del 11 de diciembre de 2026.

```bash
KIT='/mnt/c/Users/TU_USUARIO/Downloads/Vault-TV-P4-A1-k6'
SHA=94422891b3e72551b285f29e2c3c8363b5875cbd
git clone -c core.autocrlf=false https://github.com/SWARCH-1A/streaming.git ~/vault-tv-p4-a1
cd ~/vault-tv-p4-a1
git checkout --detach "$SHA"
git rev-parse HEAD
git status --short

python3 "$KIT/servidor.py" init --sha "$SHA"
python3 "$KIT/servidor.py" build --sha "$SHA"
PC1_IP='IPv4_ACTUAL_DEL_PC1'
python3 "$KIT/servidor.py" lan --sha "$SHA" --host "$PC1_IP"
python3 "$KIT/servidor.py" up --sha "$SHA" --replicas 1
python3 "$KIT/servidor.py" salud --sha "$SHA" --replicas 1
python3 "$KIT/servidor.py" ca --sha "$SHA"
```

El kit crea un proyecto separado `p4-a1-lan-<sha corto>`. Usa ese mismo checkout para todo el piloto. Comparte con PC2 únicamente el archivo público `ca.crt` y transmite por separado la huella SHA-256 que muestra el último comando. Confirma la IPv4 de cada Wi-Fi con `ipconfig`. Si hace falta una regla de firewall, usa PowerShell en PC1 con privilegios administrativos y restringe la regla a la IPv4 del segundo equipo y al puerto 3445 del primero.

```powershell
$PC1 = 'IPv4_ACTUAL_DEL_PC1'
$PC2 = 'IPv4_ACTUAL_DEL_PC2'
New-NetFirewallRule -Name 'VaultTV-P4-A1-3445' -DisplayName 'Vault TV P4 A1 LAN temporal' -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $PC1 -LocalPort 3445 -RemoteAddress $PC2 -Profile Private
```

En otra terminal del PC1, repite las variables `KIT` y `SHA` e inicia el muestreo antes de cada corrida. Cambia el nombre del CSV para cada topología y repetición y usa Ctrl+C cuando PC2 termine.

```bash
python3 "$KIT/recursos.py" "$KIT/piloto/recursos-g1-r1.csv" --proyecto "p4-a1-lan-${SHA:0:7}"
```

## Ejecutar PC2

Usa la misma versión de k6 en toda la serie. El kit se verificó con k6 2.4.0 y Windows PowerShell 5.1. Extrae el ZIP y pon el `ca.crt` del PC1 junto al script. [Publicación oficial de k6](https://github.com/grafana/k6/releases/tag/v2.4.0)

```powershell
k6 version
$PC1 = 'IPv4_ACTUAL_DEL_PC1'
$SHA = '94422891b3e72551b285f29e2c3c8363b5875cbd'
$Huella = 'HUELLA_QUE_MOSTRO_PC1'
.\Medir-A1.ps1 -Servidor $PC1 -Sha $SHA -HuellaCA $Huella -Replicas 1 -Repeticion 1 -Salida .\piloto -ConfianzaTemporal
```

El script coteja la huella, comprueba Explorar por HTTPS y registra el `requestId`. La opción de confianza temporal permite usar la CA en el almacén del usuario Windows durante la corrida. El piloto calienta 20 s a 3 solicitudes/s, deja pasar 65 s antes de cada nivel y mide 60 s a 8 y 12 solicitudes/s.

## Recoger antes de cambiar de topología

Copia los JSON del PC2 a `piloto` en el PC1. Ejecuta el recolector desde el checkout del SHA medido antes de cambiar los contenedores.

```bash
python3 "$KIT/recoger.py" "$KIT/piloto" --replicas 1 --sha "$SHA"
python3 "$KIT/servidor.py" up --sha "$SHA" --replicas 2
python3 "$KIT/servidor.py" salud --sha "$SHA" --replicas 2
```

Repite desde PC2 con `-Replicas 2`. Guarda los recursos en otro CSV y recoge con `--replicas 2`. Si el piloto registra correctamente los IDs, usa `-Salida .\serie` para tres repeticiones por variante en el orden 1→2, 2→1 y 1→2. Mantén el mismo dataset, SHA, equipo generador, versión de k6, ventanas, TLS y cuotas. En un SHA futuro, cambia `SHA` en ambos equipos y vuelve a compartir la CA de ese perfil.

## Interpretar y conservar

- Un nivel entra en la comparación con p95 ≤500 ms, errores <1 %, cero iteraciones descartadas y correlación completa con las réplicas. Un HTTP 200 parcial cuenta como error funcional. Compara la mediana de respuestas completas/s del máximo nivel elegible, con tres repeticiones por caso. La meta interna es +15 %.
- Un reparto orientativo de 40 a 60 % por réplica acredita el uso de ambas. Guarda el conteo por Gateway y la CPU/memoria junto con el ritmo y p95. Atribuye a la cuota de Discovery los casos que conservan VOD disponible y cuyo ID coincide con el 429 de la lectura de Discovery en Core. Conserva aparte los HTTP 429 que recibe directamente k6 y los IDs sin correlación.
- Adjunta JSON, `resumen.csv`, `comparacion.json`, recursos, perfil y SHA de cada corrida al registro de integración. El piloto y las pruebas de regresión tienen sus propias ventanas. El comprobador `Comprobar-LAN.ps1` incluido en el ZIP prueba Catálogo, Explorar, rutas reservadas y los seis puertos históricos. [Contrato y comprobador](../README.md#regresión-de-seguridad-sobre-la-integración)

Para cerrar, detén el perfil con `python3 "$KIT/servidor.py" down --sha "$SHA"` y restaura loopback con `python3 "$KIT/servidor.py" lan --sha "$SHA" --loopback`. Si creaste la regla temporal en PC1, retírala con `Remove-NetFirewallRule -Name 'VaultTV-P4-A1-3445'`.

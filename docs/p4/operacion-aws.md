# Vault TV en AWS: guía del equipo

Esta guía sirve para encender Vault TV en AWS, tumbar piezas a propósito y ver qué pasa con las peticiones. Para hacerlo en tu computador, usa la [guía local](operacion-local.md). El orden de la sustentación está en el [guion](guion-demo-aws.md).

Todos los comandos se ejecutan desde la raíz del repositorio `streaming`, en la rama `deploy/cloud-2`. En Windows usa una terminal de Ubuntu WSL.

## 1. Preparar tu computador (una vez)

1. Instala AWS CLI v2, Python 3.10 o superior, `ssh`, `jq`, `curl`, `openssl` y Git.

2. Descarga el código:

   ```bash
   git clone --branch deploy/cloud-2 https://github.com/SWARCH-1A/streaming.git
   cd streaming
   ```

3. Configura el perfil AWS con los datos que te pase Ivan. Tiene que llamarse `vault-tv-terraform`, porque los scripts lo buscan con ese nombre.

   ```bash
   aws configure --profile vault-tv-terraform
   aws sts get-caller-identity --profile vault-tv-terraform --query Arn --output text
   ```

   Debe salir un ARN que termina en `assumed-role/VaultTVTerraform/...` o en tu usuario.

4. Descomprime el kit que te pasó Ivan (`vault-tv-kit.zip`) en la raíz del repositorio:

   ```bash
   unzip ~/Downloads/vault-tv-kit.zip
   chmod 600 infra/cloud/.state/operator
   ```

   El kit trae la llave SSH, las huellas de las máquinas, el inventario y la CA pública. Git ignora la carpeta `infra/cloud/.state/`, así que no se sube al repositorio. No la publiques.

5. Envíale a Ivan tu IP pública:

   ```bash
   curl -fsS https://checkip.amazonaws.com
   ```

   Ivan la autoriza con este comando, cambiando la IP y el nombre:

   ```bash
   python3 infra/cloud/recover_operator.py allow --cidr 203.0.113.10 --name ana
   ```

   Si cambias de red (casa, universidad, datos del celular), tu IP cambia. Hay que repetir este paso.

## 2. Encender y apagar

Solo una persona enciende a la vez:

```bash
python3 infra/cloud/power.py start
```

Tarda unos 3 minutos. Al final debe decir `Start verified` y mostrar la URL `https://3.137.126.88:3445`.

`start` programa un apagado automático 6 horas después. Si encendieron en la noche, hay que volver a encender en la mañana antes de la demo.

Para ver el estado o apagar todo:

```bash
python3 infra/cloud/power.py status
python3 infra/cloud/power.py stop
```

Apaguen al terminar cada práctica. Cada hora encendida cuesta dinero.

## 3. Cargar los comandos cortos

En cada terminal nueva:

```bash
source infra/cloud/vault.sh
```

Esto carga estos comandos:

- `vault_estado`: lista las 8 máquinas y si están encendidas.
- `vssh app-b 'docker ps'`: corre un comando en una máquina. Sin comando, abre una sesión.
- `peticion /api/screens/explore`: hace una petición con un ID propio y muestra el HTTP y el tiempo.
- `trafico /api/screens/explore`: hace una petición por segundo hasta que presiones Ctrl+C.
- `quien`: dice qué Gateway atendió la última petición. También acepta un ID: `quien p4-abc123`.
- `explorar`: dice si la pantalla Explorar salió completa o parcial.
- `rabbit`: muestra los nodos vivos del clúster RabbitMQ.

Las máquinas y sus contenedores:

```text
edge   WAF, Caddy, Consul               streaming-local-proxy-1, streaming-local-discovery-registrar-1
app-a  Gateway 1, Web SSR, RabbitMQ 1   streaming-local-gateway-1, streaming-local-web-1, streaming-local-broker-1-1
app-b  Gateway 2, reserva SSR, Rabbit 2 streaming-local-gateway-2-1, streaming-local-web-spare-1, streaming-local-broker-2-1
core   Core, caché del Catálogo         streaming-local-core-1, streaming-local-catalog-cache-1
chat   Chat, RabbitMQ 3                 streaming-local-chat-1, streaming-local-broker-3-1
vod    VOD                              streaming-local-vod-1
media  MediaMTX                         streaming-local-media-server-1
```

## 4. Ver a dónde va una petición

```bash
peticion
quien
```

Ejemplo real:

```text
23:12:57 p4-6dd80a54509b HTTP 200  1.418656s
p4-6dd80a54509b entrada -> gateway-2
```

Si pides una página (`peticion /`), salen dos líneas. La primera dice qué Gateway recibió la página y qué SSR la renderizó (`primary` o `spare`). La segunda es la lectura que el SSR le hizo después a un Gateway por medio de Consul.

```text
p4-43b5ee70307e entrada -> gateway -> SSR primary
p4-43b5ee70307e lectura interna del SSR -> gateway-2
```

## 5. Escenarios

Prueben un escenario a la vez. Al terminar cada uno, dejen todo como estaba.

### Load Balancer (rendimiento 1)

Con script:

```bash
python3 labs/p4-cloud/demo-p4-aws.py reparto   # 12 peticiones con los dos Gateways
python3 labs/p4-cloud/demo-p4-aws.py a1        # primero con un Gateway, después con dos
```

Resultado de la prueba: `Reparto {'gateway': 6, 'gateway-2': 6} · completas 12/12`.

A mano, tumbando un Gateway. En una terminal deja `trafico`. En otra:

```bash
vssh app-b 'docker stop --timeout 1 streaming-local-gateway-2-1'
# mira la otra terminal: todas siguen en HTTP 200, ahora solo por gateway
vssh app-b 'docker start streaming-local-gateway-2-1'
```

### Cache-Aside (rendimiento 2)

```bash
python3 labs/p4-cloud/demo-p4-aws.py a2
```

Hace 24 lecturas del Catálogo con la caché apagada y 24 con la caché caliente. Tarda cerca de un minuto porque reinicia Core. Resultado de la prueba:

```text
apagada: 24/24 válidas · 0 hits · 24 bypass · SQL/válida = 1.000
caliente: 24/24 válidas · 22 hits · 0 bypass · SQL/válida = 0.125
Reducción SQL por respuesta válida: 87.5% · meta ≥50%
```

Esperen el mensaje `Configuración inicial del Catálogo restaurada` antes de seguir.

### Replicación con reserva fría (confiabilidad 1)

```bash
python3 labs/p4-cloud/demo-p4-aws.py primario   # deja el SSR principal y la reserva apagada
python3 labs/p4-cloud/demo-p4-aws.py b3         # tumba el SSR dos veces: sin y con controlador
python3 labs/p4-cloud/demo-p4-aws.py primario   # vuelve al principal
```

Resultado de la prueba:

```text
SIN controlador de la reserva · deteniendo solo web en app-a
demo-c1d40fd87869  gateway-2 → primary  HTTP 503  HTML válido=False
CON controlador de la reserva · misma caída de web
23:06:36 ssr: web probe failed (1)
23:06:37 ssr: web probe failed (2)
23:06:39 ssr: web-spare starting on app-b (+3.0 s)
23:06:41 ssr: the Gateways now use web-spare (+5.3 s)
demo-bc8f7da678c7  gateway → spare  HTTP 200  HTML válido=True
Primer fallo HTTP observado → HTML válido: 6.0 s (meta ≤60 s).
```

Si `b3` falla o lo cortas con Ctrl+C, corre `primario` antes de repetir.

### Service Discovery (confiabilidad 2)

En una terminal mira la salud que ve Consul (Ctrl+C para salir):

```bash
vssh edge 'docker exec streaming-local-discovery-registrar-1 sh /opt/discovery/watch.sh'
```

En otra, tumba y levanta el Gateway 2:

```bash
vssh app-b 'docker stop --timeout 1 streaming-local-gateway-2-1'
vssh app-b 'docker start streaming-local-gateway-2-1'
```

En la primera terminal `gateway-2` pasa de `passing` a `critical` y vuelve a `passing`. Para ver a qué Gateway lee el SSR:

```bash
peticion '/search?q=p4'
quien
```

### Cluster RabbitMQ (confiabilidad 3)

```bash
rabbit                                               # 3 nodos vivos
vssh app-b 'docker stop streaming-local-broker-2-1'
rabbit                                               # 2 nodos: siguen la mayoría
peticion                                             # el sistema sigue respondiendo
vssh app-b 'docker start streaming-local-broker-2-1'
sleep 20; rabbit                                     # vuelven los 3
```

Para ver el líder de la cola de auditoría:

```bash
vssh chat 'docker exec -u rabbitmq streaming-local-broker-3-1 rabbitmqctl -q list_queues -p streaming-p2 name leader members --formatter json' | jq -c '.[] | select(.name=="audit.waf")'
```

### Circuit Breaker (confiabilidad 4)

```bash
explorar                                        # parcial false: VOD sano
vssh vod 'docker pause streaming-local-vod-1'   # VOD congelado
for i in $(seq 1 40); do explorar & sleep 0.25; done | sort | uniq -c; wait
vssh vod 'docker unpause streaming-local-vod-1'
```

Resultado de la prueba: las 40 respuestas fueron `{"parcial":true,"vod":"UNAVAILABLE","discovery":"AVAILABLE"}`, es decir, HTTP 200 con Discovery aunque VOD no respondía. Para ver que se abrió el circuito en cada Gateway:

```bash
for x in 'app-a gateway' 'app-b gateway-2'; do
  read -r maquina servicio <<< "$x"
  vssh "$maquina" "docker logs --since 3m streaming-local-$servicio-1 2>&1" |
    jq -rc 'select(.event? == "circuit_state") | "\(.instance) \(.from) -> \(.to)"'
done
```

Sale `gateway CLOSED -> OPEN` y `gateway-2 CLOSED -> OPEN`. Unos 15 s después de reanudar VOD, `explorar` vuelve a `parcial:false`.

### Seguridad e interoperabilidad

```bash
peticion /api/taxonomy      # HTTP 200: ruta pública
peticion /actuator/health   # HTTP 404: ruta interna bloqueada por Caddy
```

Para OBS: entra a `https://3.137.126.88:3445/studio`, copia el servidor RTMPS (`rtmps://13.185.241.106:11938/live`) y la clave en OBS, y abre el directo en otro navegador.

## 6. Si algo quedó mal

```bash
vssh app-b 'docker start streaming-local-gateway-2-1'
vssh app-b 'docker start streaming-local-broker-2-1'
vssh vod 'docker unpause streaming-local-vod-1'
python3 labs/p4-cloud/demo-p4-aws.py primario
```

Si sigue mal, `python3 infra/cloud/power.py start` vuelve a levantar todo sin perder datos.

Errores comunes:

- `Connection timed out` en SSH: tu IP no está autorizada. Repite el paso 5 de la sección 1.
- `La máquina app-b no está encendida`: corre `power.py start`.
- `Unable to locate credentials`: falta el perfil `vault-tv-terraform`.

## 7. Para Ivan: regenerar llaves y kit

Si se pierde la llave o hay que rehacer el kit, con las máquinas encendidas y el perfil `vault-tv` (acceso completo):

```bash
python3 infra/cloud/recover_operator.py outputs   # inventario desde AWS
python3 infra/cloud/recover_operator.py key       # llave nueva instalada en las 8 máquinas
python3 infra/cloud/recover_operator.py images    # digests de las imágenes ya publicadas en ECR
python3 infra/cloud/recover_operator.py kit --output ~/vault-tv-kit.zip
```

`images` no compila nada: solo lee de ECR las imágenes ya publicadas. Las máquinas las descargan desde ECR.

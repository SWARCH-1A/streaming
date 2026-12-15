# P4 en AWS: ocho máquinas y arranque de la demo

La topología vigente usa **ocho m7i-flex.large de 2 vCPU/8 GiB**, 16 vCPU en total:
siete anfitriones de aplicación y un generador de carga separado. Se ajusta al
cupo y a los tipos admitidos por la cuenta. Los 37 servicios definidos incluyen
trabajos de inicialización y la reserva SSR; no son 37 máquinas.
[Decisión y límites](../../docs/adr/ADR-039-despliegue-nube-ec2.md).

| Nodo | Responsabilidad |
| --- | --- |
| edge | WAF, Caddy navegador/móvil, Consul, registro, SMTP de ensayo y coordinador de red |
| app-a | Gateway 1, SSR primario, RabbitMQ 1 y Notificaciones |
| app-b | Gateway 2, SSR de reserva, RabbitMQ 2 y Auditoría |
| core | Core, PostgreSQL, caché de Catálogo y entrada privada al broker |
| media | Live/PostgreSQL, dos MediaMTX, HAProxy/controlador y Media Recorder |
| chat | Chat, Redis/PostgreSQL y RabbitMQ 3 |
| vod | VOD, PostgreSQL y MinIO |
| load-http | k6, publicadores y reproductores de ensayo; sin servicios de negocio |

El constructor es app-a antes de medir. Los Gateways, SSR y nodos RabbitMQ tienen
anfitriones diferentes. Los dos orígenes MediaMTX comparten anfitrión y volumen de
captura con Recorder: se balancean procesos, sin tolerancia a la caída de ese host.

## Mañana: arrancar y comprobar

El [manual de operación AWS](../../docs/p4/operacion-aws.md) prepara el acceso
individual y las pruebas de tráfico. El [guion de la demo](../../docs/p4/guion-demo-aws.md)
recoge la secuencia para la sustentación.

Desde la raíz del mismo checkout y equipo del operador, con AWS configurado:

```sh
python3 infra/cloud/power.py start
python3 infra/cloud/power.py status
```

`start` enciende exclusivamente las EC2 del estado Terraform, actualiza sus IP de
administración, espera Docker, rearma una **parada a las seis horas**, recupera la
red y los servicios y comprueba HTTPS. Usa las imágenes ya compiladas por digest;
no reconstruye. Las IP elásticas de navegador/móvil e ingesta permanecen estables.
El comando muestra los orígenes. Las entradas HTTPS y RTMPS usan certificados
públicos de Let's Encrypt para sus IP; los clientes normales verifican TLS con
su almacén de confianza. La CA del proyecto se conserva para conexiones internas.
No se depende de DNS dinámico para abrir la aplicación.

Los certificados IP duran aproximadamente seis días. `start` comprueba que resten
al menos doce horas y renueva cuando hace falta. La renovación abre el puerto 80
de la entrada solo durante el desafío ACME y retira esa regla al terminar. Los
puertos estables son 3445/3446 en edge y 11938 en media.

Para terminar antes y conservar datos, certificados, imágenes e IP de entrada:

```sh
python3 infra/cloud/power.py stop
```

No usar `terraform destroy` ni `nodes_enabled=false` entre sesiones: eliminan las
instancias y sus discos de ensayo. Una parada conserva discos e IP elásticas,
que siguen facturándose. La parada automática es una protección de duración, no
un límite monetario de AWS.

## Archivos privados que se deben conservar

- `infra/cloud/.state/operator`: llave SSH; nunca sale del equipo del operador.
- `infra/cloud/.state/known_hosts`, `ca.crt` e `images.json`.
- `infra/cloud/terraform/terraform.tfstate` y `terraform.tfvars.json`.
- La configuración AWS del usuario, fuera del repositorio.

Todos están ignorados por Git. El binario Terraform del operador se conserva en
`.state/bin/terraform` cuando no hay instalación del sistema. La CA privada y las
credenciales de aplicación permanecen en el nodo edge. `ca.crt` es pública y se usa
en los clientes privados del ensayo; no compartir `ca.key`, hojas privadas ni
environment.env. Los secretos no forman parte de las imágenes ECR.

## Aprovisionar desde cero

Se necesitan AWS CLI v2, Terraform >=1.6, Python >=3.9, SSH y una clave propia.
Terraform 1.14.3 y el proveedor AWS fijado en el lockfile se usaron en esta revisión.

```sh
mkdir -p infra/cloud/.state
chmod 700 infra/cloud/.state
ssh-keygen -t ed25519 -f infra/cloud/.state/operator
cd infra/cloud/terraform
cp terraform.tfvars.example terraform.tfvars
# Completar clave pública, admin_cidrs, resource_prefix y source_sha.
terraform init
terraform validate
terraform plan -out=tfplan
terraform apply tfplan
```

`topology.json` es la única asignación que consumen Terraform y deploy.py. Los
prechecks bloquean más de ocho nodos o más de 16 vCPU, antes de crear instancias.
`power.py start` y la recuperación de SSH de deploy.py autorizan la IP actual del
operador como /32 y la conservan en los tfvars privados, manteniendo los permisos
anteriores. No cambian interfaces ni rutas del PC.
La instalación conserva `ami_id` con la AMI desplegada; así una imagen Ubuntu nueva
no provoca reemplazos en un plan posterior. La confianza SSH se asocia al ID de EC2,
reutilizando la clave ya conocida, y se conserva aunque cambie la IP pública del nodo.
No reutilizar el prefijo, estado ni par de claves de otra instalación.

La primera instalación se prepara en etapas, con un SHA de aplicación fijo:

```sh
python3 infra/cloud/deploy.py all --ref "$SHA" \
  --key infra/cloud/.state/operator --known-hosts infra/cloud/.state/known_hosts \
  --ca-out infra/cloud/.state/ca.crt
```

Las etapas son sync, swarm, init, networks, state, build, up y check. Docker Swarm
provee redes overlay attachable; los servicios conservan sus identidades TLS y
segmentación de Compose. Cada trabajador recibe solo los archivos y credenciales
que necesitan sus servicios. Las anclas de red son auxiliares, no componentes de
negocio ni réplicas adicionales.

## Imágenes y versión

El constructor publica once imágenes privadas ECR con etiquetas inmutables del
SHA completo. `images.json` registra sus digests; up descarga esos digests en los
nodos que los necesitan. AWS permanece autenticado en el operador: solo se envía
por stdin/SSH una contraseña temporal de ECR, que se borra al terminar.

También se puede completar la publicación desde un constructor temporal con el
checkout exacto y dev.py init ya ejecutado:

```sh
python3 infra/cloud/build.py --host "$BUILDER_IP" --sha "$SHA" \
  --key infra/cloud/.state/operator --known-hosts infra/cloud/.state/known_hosts
```

## Balanceo MediaMTX

compose.media-pool.yaml coloca HAProxy leastconn ante dos MediaMTX. Solo HAProxy
publica RTMPS; ambos orígenes presentan el nombre estable de ingesta en su TLS.
Live conserva una autoridad de sesión y callbacks HMAC distintos por origen.
El ensayo tiene diez cupos globales y cinco por origen. HLS y corte siguen el
origen persistido de cada generación, sin repartir segmentos al azar.

media-router consulta por HTTPS la salud y aceptación de Live y actualiza HAProxy
por un socket de loopback en su espacio de red compartido. Ante salud desconocida,
drena asignaciones nuevas y conserva conexiones existentes. Ambos MediaMTX y
Recorder comparten media-native-recordings para preservar las grabaciones.

La aceptación exige seis publicaciones por una URL, HLS de las seis sesiones,
drenaje/reconexión con el mismo sessionId y VOD de ambas generaciones. Las pruebas
de configuración/controlador no sustituyen esa aceptación audiovisual. El
[perfil Kubernetes](../media/origin-pool/README.md) sigue disponible como alternativa
con autoescalado y PVC ReadWriteMany; no se mezcla con esta red Swarm.

## Pruebas

```sh
python3 -m unittest discover -s infra/cloud -p 'test_*.py'
python3 -m unittest discover -s infra/media/origin-pool -p 'test_*.py'
```

[A1](../../labs/p4-a1/README.md) usa generador separado, Consul activo y caché
apagada. [A2](../../labs/p4-a2/README.md) fija dos Gateways y cambia solo la caché.
Cada resultado identifica SHA, fixture, hardware, cuotas, ventana, contenido válido,
p95, descartadas, requestId, SQL y recursos. Pilotos y pruebas funcionales se
distinguen de las series formales y de los resultados históricos P3.

La [metodología cloud](../../docs/p4/README.md) y el
[arnés](../../labs/p4-cloud/README.md) describen los escalones de dos minutos,
la generación exclusiva en AWS y las figuras reproducibles. El generador puede
usar hasta seis direcciones privadas reales de su interfaz para representar
clientes independientes; no son máquinas adicionales ni cabeceras de identidad
simuladas. A1/A2 usan siempre la dirección primaria. `generator_client_ips=6`
reserva los offsets 3000..3004 del subnet; se debe comprobar que estén libres
antes de aplicar y ejecutar clients.configure a través del arnés para configurarlos
en el invitado. No se modifican cuotas de aplicación, WAF, TLS ni ACL.

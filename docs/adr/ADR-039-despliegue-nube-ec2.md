# ADR-039 · Despliegue P4 en ocho EC2 con imágenes inmutables

- Estado: configuración elegida para el ensayo; aceptación integrada en ejecución.
- Fecha: 2026-12-14.
- Alcance: SPEC-24, A1/A2 y el perfil Media de ADR-037.
- Base: rama p4/nube en 83365ad y aplicación fijada en f715bbb.

## Contexto

La rama Nube repartía los servicios en siete EC2. El intento de ampliar a 37
recibió VcpuLimitExceeded (cupo regional 16); c7i.xlarge, de 4 vCPU/8 GiB, fue
rechazado por el plan Free Tier. El rol tampoco podía solicitar aumentos de cuota.
Se acuerda usar los recursos disponibles y conservar al menos seis horas de
operación dentro de USD 100, con arranque reproducible para la sustentación.

## Decisión

Se usan ocho m7i-flex.large de 2 vCPU/8 GiB, en una zona de us-east-2: siete nodos
de aplicación y un generador separado. topology.json es la única asignación de
servicios de Terraform y del desplegador. Los prechecks bloquean más de ocho EC2
o más de 16 vCPU. El cupo y la capacidad de cuenta no se sustituyen por declarar
más recursos en Terraform ni por usar Kubernetes.

Los tres RabbitMQ, ambos Gateways y ambos SSR se distribuyen entre anfitriones
distintos. WAF/relay comparten su spool. Los dos orígenes MediaMTX y Recorder
comparten anfitrión y volumen de captura; HAProxy reparte RTMPS y su controlador
respeta salud y drenaje de Live. Se conserva una sola autoridad Live. Este perfil
balancea medios sin exigir Kubernetes ni almacenamiento compartido entre hosts.
No acredita tolerancia a la caída del host de medios ni autoescalado de pods.

Swarm provee redes overlay attachable, con TLS e identidades de los servicios.
Compose opera cada proceso en su anfitrión. El WAF publica HTTPS de navegador y
móvil; HAProxy publica la única URL RTMPS. SSH solo acepta los CIDR del operador.
Las entradas edge y media usan IP elástica para conservar origen y certificados.

app-a construye antes de las mediciones y publica once imágenes privadas ECR.
Sus etiquetas son inmutables y el manifiesto conserva los digests. Los nodos
descargan el mismo artefacto por digest, sin recompilar réplicas. Las credenciales
AWS permanecen en el operador; el acceso temporal a ECR viaja por stdin/SSH y se
elimina tras usarlo. Edge conserva la CA privada y distribuye solo los archivos
y credenciales necesarios para cada trabajador.

power.py start recupera las EC2 existentes, rearma una parada a las seis horas,
restablece red/servicios y comprueba HTTPS. power.py stop conserva datos, CA,
imágenes y direcciones de entrada. Los discos se conservan entre sesiones; no
se usa nodes_enabled=false para apagar la demo. La cuenta conserva cargos de
EBS/EIP cuando el cómputo está detenido. Se documenta el costo estimado con las
tarifas consultadas y las diferencias frente al consumo efectivamente facturado.

## Evidencia y límites

Un plan o una imagen publicada no acreditan el sistema integrado. Las corridas
identifican hardware, SHA, fixture, límites, ventanas y resultados observados.
La aceptación de medios requiere seis publicaciones, HLS, reconexión conservando
sessionId y VOD entre generaciones. El ensayo stop/start debe comprobar de nuevo
entrada, sesión, Catálogo y Explorar, además de salud y estado del clúster.

Las mediciones cloud y P3 en PC no se comparan en valores absolutos sin declarar
hardware y entorno. Edge concentra la entrada y el gestor de red; las bases y
Live también conservan dominios de fallo únicos. Se conservan el aislamiento,
TLS y las reglas de autorización del perfil integrado.

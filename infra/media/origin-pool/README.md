# Orígenes MediaMTX en Kubernetes

Para EC2/Swarm existe además un [perfil estático de dos orígenes](../../cloud/README.md),
sin dependencia de Kubernetes. Conserva el control de sesión y los callbacks de
este perfil. Sus orígenes comparten anfitrión con Recorder para mantener el
volumen de captura. Su validación se informa por separado y no acredita el
autoescalado de este manifiesto.

OBS usa una sola URL, por ejemplo `rtmps://ingest.example.test:1936/live`, y la clave que
muestra el Estudio. HAProxy distribuye conexiones nuevas a los orígenes disponibles
según el número de conexiones en curso. TLS termina en MediaMTX. Live admite la
publicación según el cupo global y el del origen autenticado, y registra en
PostgreSQL el origen de la generación activa.

Si OBS reconecta dentro de la gracia y llega a un origen con cupo, Streaming puede
admitirlo como nueva generación de la misma sesión. HLS retoma la reproducción por
`/hls/{sessionId}/…` cuando valida el medio de esa generación. Durante el corte de la
fuente puede haber una pausa. Cada origen escribe las capturas en el mismo PVC con
rutas independientes por sesión, generación y rendición.

## Despliegue

El manifiesto complementa una instalación Kubernetes de Vault TV. Se requiere Live con
esta versión, PostgreSQL migrado, Media Recorder, VOD y acceso al registro de
contenedores. Los orígenes y Media Recorder comparten **el mismo PVC ReadWriteMany**
en `/data/native`, con permisos para UID/GID 10001. Aplica las migraciones de Streaming y
del adaptador Media mediante sus comandos de una sola ejecución antes de iniciar Live.

Genera el manifiesto con la imagen personalizada del repositorio publicada en el
registro del clúster. Ajusta límites y recursos al entorno que vas a medir.

```sh
python3 infra/media/origin-pool/render.py \
  --namespace vault \
  --media-image registry.example.test/vault/mediamtx:c5 \
  --ingest-domain ingest.example.test \
  --recordings-claim vault-native-recordings \
  --minimum 1 --maximum 3 --capacity 5 --platform-limit 15 \
  > /tmp/vault-media-origins.yaml
```

El manifiesto crea un Servicio TCP `LoadBalancer` para HAProxy y un Servicio
headless privado para los pods MediaMTX. Apunta el DNS público configurado en
`--ingest-domain` al balanceador de Kubernetes, puerto 1936. Configura la red para que
solo HAProxy alcance el puerto RTMPS de los orígenes. Live consulta sus listeners
privados en 9997 y 8888. Los orígenes llaman al listener HTTPS de autorización de Media
en 8090 y el controlador al listener privado de Live en 8091. El socket de control de
HAProxy queda dentro del pod del balanceador.

Prepara los siguientes Secrets en el namespace antes de aplicar el manifiesto.

| Secret | Claves | Uso |
| --- | --- | --- |
| `media-origin-settings` | `MEDIA_AUTH_TOKEN`, `MEDIA_HLS_SECRET`, `STREAMING_CERT_FINGERPRINT` | Los mismos valores que Live y el adaptador. El init container deriva un token HMAC-SHA256 distinto por ordinal. |
| `media-origin-internal-tls` | `tls.crt`, `tls.key` | Certificado con SAN para los DNS privados de los pods. Su CA debe estar en la confianza saliente de Live. |
| `media-origin-public-tls` | `tls.crt`, `tls.key` | Certificado confiable para OBS con el SAN del único nombre público de ingesta. Todos los orígenes montan este certificado. |
| `media-origin-operator` | `token`, `ca.crt` | Token interno de al menos 32 caracteres y CA del listener privado de Streaming. |

Configura Live con `envFrom` del ConfigMap `media-origin-streaming` y con
`STREAMING_MEDIA_ORIGIN_OPERATOR_TOKEN` desde `media-origin-operator/token`. El
ConfigMap configura `STREAMING_RTMP_INGEST_BASE_URL` con el nombre público. Si Live
también tiene una variable explícita con ese nombre, reemplázala con el mismo valor.
Conserva las variables obligatorias del adaptador y usa `media-origin-0` como ID
principal. Las URLs base de Control API y HLS del adaptador pueden apuntar al primer
pod. `STREAMING_MEDIAMTX_HLS_INTERNAL_BASE_URL` apunta al adaptador Live que sirve
`/hls`. Usa las mismas credenciales Basic de Control API en Streaming y Media Adapter.
Cambia `--auth-url` y `--operator-url` si los listeners privados tienen otro nombre.
El autorregistro de orígenes usa la conexión habitual a PostgreSQL.

Aplica el manifiesto en el clúster y arranca Live con esa configuración. Usa
`kubectl -n vault get pods,services` para comprobar los destinos antes de habilitar
la entrada. Para instalar sobre un servicio existente, conserva el nombre RTMPS
público, espera el cierre de las emisiones y migra su DNS al balanceador.

## Escalado y reversión

El controlador lee la carga desde Live y sincroniza los destinos de HAProxy cada
cinco segundos. Cuando queda un cupo libre o menos y el límite global permite
más emisiones, solicita una réplica. Espera a que termine de arrancar antes de
solicitar otra. HAProxy comprueba el listener TCP y admite el número configurado de
conexiones por origen. Si todos se saturan, deja conexiones en cola por hasta 15
segundos. Si el arranque toma más tiempo, OBS puede reintentar por la misma URL.

Para reducir, el escalador espera capacidad sobrante durante 180 segundos y drena el
último ordinal. Live bloquea nuevas admisiones a ese origen y HAProxy deja de
asignarle conexiones. El controlador reduce una réplica tras 30 segundos sin
sesiones activas o en reconexión. Puede cancelar el drenaje si sube la demanda.
Media Recorder sigue leyendo las capturas del PVC tras el retiro del pod.

El máximo define cuántos orígenes pueden existir. El balanceador y el controlador
corren juntos en un único pod en este perfil. Durante un reinicio de ese pod, los
emisores deben reconectar. El escalado de nodos de cómputo y la alta disponibilidad
de la entrada se evalúan con la topología del clúster. Live conserva su propietario
único y VOD su recorrido de importación. Más espectadores sobre una sola emisión
y la escala de lecturas VOD requieren sus propias pruebas de carga.

Para revertir, programa una ventana sin emisiones y comprueba cero sesiones en la
consulta de estado. Suspende la entrada pública durante el cambio de perfil y
conserva el PVC hasta que terminen las importaciones. Vuelve a apuntar la misma URL
pública al destino directo. El perfil Compose directo omite
`STREAMING_MEDIA_ORIGINS` y usa cinco cupos por defecto, ajustables con
`STREAMING_MAX_LIVE_SESSIONS`.

## Verificación

Arranca un origen y mantén cinco emisores. Comprueba que la sexta conexión, por la
misma URL RTMPS, entra al aparecer la réplica adicional y que los seis manifiestos y
segmentos HLS responden. Drena el primer origen y reconecta un emisor a través del
balanceador. Comprueba el mismo `sessionId`, la generación nueva y el retorno de HLS.
Termina una publicación del segundo origen y verifica la grabación `READY` y sus
segmentos VOD. Mide el tiempo de entrada de la réplica y CPU, memoria y red en el
entorno objetivo.

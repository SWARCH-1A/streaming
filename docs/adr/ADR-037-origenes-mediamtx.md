# ADR-037 · Balanceo y escalado de orígenes MediaMTX

**Estado** · Perfil Kubernetes optativo existente; integración estática EC2/Swarm en validación.

## Contexto

Live contabilizaba cinco sesiones simultáneas y usaba un único origen MediaMTX. Ese
límite era una regla de admisión. Cada publicación RTMPS, espacio de rutas y segmentos
HLS pertenece al proceso que recibe la emisión. La ruta pública HLS usa el identificador
de sesión. OBS necesita conservar un servidor estable entre emisiones y reconexiones.

## Decisión

Publicar una URL RTMPS con un balanceador TCP HAProxy frente a los MediaMTX. Usar
`leastconn` y un máximo de conexiones por origen para las publicaciones largas. Live
autoriza la conexión en el origen que la recibió y aplica los cupos global y por
origen bajo el mismo bloqueo en PostgreSQL. El callback HTTP se autentica con una
credencial ligada al origen y ese identificador integra la huella de autorización.
El adaptador persiste el ID del origen en el binding y lo usa para HLS, verificación,
preview y corte de esa generación.

Una conexión activa conserva su origen durante el drenaje. Tras una pérdida, OBS
reconecta con la misma URL y clave. Si la sesión está en gracia, la fuente anterior
está liberada y hay cupo donde cayó la conexión, Live asigna la nueva generación al
origen receptor y conserva el `sessionId`. La generación permite rechazar callbacks
obsoletos. Las grabaciones usan una raíz compartida para que Media Recorder importe
los journals de las generaciones después de terminar la emisión.

El perfil Kubernetes arranca orígenes en un StatefulSet. El controlador usa cupos
activos para decidir cuántas réplicas mantener y controla a qué destinos puede enviar
HAProxy. Se conserva un único control de sesión Live. La entrada usa un balanceador
HAProxy con un controlador en el mismo pod. El reinicio de ese pod requiere
reconexión de los emisores. La disponibilidad de entrada se mide con el clúster
elegido.

El perfil EC2 de [ADR-039](ADR-039-despliegue-nube-ec2.md) usa dos orígenes fijos con
la misma admisión y afinidad por generación. `compose.media-pool.yaml` publica
únicamente HAProxy; los listeners RTMPS de ambos MediaMTX permanecen privados.
Un controlador consulta por HTTPS la salud y la aceptación autoritativas de Live y
aplica `ready`/`drain` al balanceador. Si no puede verificar la salud, deja de
asignar conexiones nuevas y conserva las existentes. El socket administrativo
escucha solo en loopback, dentro del espacio de red compartido por el controlador
y HAProxy. Los callbacks usan un HMAC diferente por origen.

En EC2 los dos orígenes y Media Recorder comparten anfitrión y volumen de captura.
Esto permite balancear procesos y conservar grabaciones entre generaciones;
no acredita tolerancia a la caída de ese anfitrión ni autoescalado Kubernetes.
Separarlos en anfitriones requiere antes almacenamiento compartido durable, como
el PVC ReadWriteMany exigido por el perfil Kubernetes. El cupo de ensayo EC2 es
de diez sesiones, cinco por origen; el perfil ordinario conserva cinco.

Una reserva manual por emisión obligaría a modificar el destino en OBS cuando
cambiara la asignación. Un reparto TCP sin estado de sesión tampoco bastaría por sí
solo, porque HLS y los callbacks deben seguir el origen de la generación vigente.
El perfil combina reparto por conexión con admisión y seguimiento de sesión.

## Evidencia del prototipo

En Docker, cinco emisores RTMPS llenaron el primer MediaMTX y el sexto entró tras
arrancar manualmente el segundo. Los seis usaron la misma URL y entregaron segmentos
HLS. Al drenar el primer origen, un emisor reconectó por la misma URL y clave al
segundo y conservó su `sessionId`. HLS volvió a entregar segmentos. La sesión
reconectada quedó en un solo VOD reproducible, con segmentos de ambas generaciones.
Una grabación independiente del segundo origen también llegó a `READY`.

Las pruebas del controlador cubren aumento, espera de arranque, drenaje y cancelación
ante demanda nueva. Queda pendiente aplicar el manifiesto en la nube y medir la
admisión con el bitrate previsto. La configuración y el ensayo están en la
[guía de orígenes](../../infra/media/origin-pool/README.md).

La integración EC2 debe acreditar seis publicaciones por una URL, HLS por sesión,
drenaje y reconexión con el mismo `sessionId`, y VOD reproducible con segmentos de
ambas generaciones. Las comprobaciones de configuración y del controlador no
sustituyen esa aceptación audiovisual ni una medición de capacidad.

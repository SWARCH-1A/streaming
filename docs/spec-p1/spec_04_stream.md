# SPEC-04 Sesión en vivo e integración multimedia P1

> Perfil de la primera entrega. Para P2 rigen el [alcance vigente](../alcance_p2.md),
> las [SPEC P2](../spec-p2/README.md) y [ADR-015](../adr/ADR-015-arquitectura-p2.md).
> Este documento conserva contratos y aceptación de P1; no acredita las ampliaciones de P2.


- **Módulo:** streaming
- **Padre:** Ninguno
- **Prioridad:** P1

## 1. Contexto y problema

Esta SPEC cubre RF-017…RF-026: recibir una señal, gestionar la sesión, reproducirla y mostrar
sus metadatos y espectadores. La entrega debe incluir video real. Solo marcamos LIVE cuando
se comprueba que el medio es reproducible.

## 2. Definición del componente

Streaming conecta el programa de emisión RTMP, el servidor multimedia y el reproductor HLS.
El backend controla la sesión mediante los contratos de SPEC-10 y los flujos de SPEC-11.
Las opciones de calidad y el transcoding quedan fuera de P1.

## 3. Historia de usuario

Como broadcaster, quiero emitir una señal audiovisual desde mi canal; como espectador, quiero reproducirla y conocer su estado e información.

## 4. Alcance

### Dentro de P1

- El propietario prepara título y categoría requeridos y hasta cinco etiquetas opcionales. Una publicación RTMP válida inicia automáticamente la sesión. El servidor RTMPS publicado en el Estudio permanece fijo entre emisiones.

- Cada canal tiene una configuración persistente `streamId` que se reutiliza al terminar una emisión. Una publicación nueva abre una sesión con `sessionId` nuevo. Una reconexión válida dentro de la gracia conserva ese identificador.

- Cada emisión nueva incrementa `streamGeneration` monotónica por `streamId`; reconexión dentro de gracia reutiliza `sessionId`/generación y crea sourceGeneration nueva.

- Crear y editar metadata tanto OFFLINE como LIVE; crear la configuración entrega una clave privada RTMP una vez y se puede rotar solo estando OFFLINE. Para OBS, el estudio entrega servidor base sin credenciales y únicamente la clave opaca `sk_...` como clave de retransmisión, sin streamId ni parámetros de usuario/contraseña; se usa Servicio: Personalizado con «Usar autenticación» desactivado. Streaming identifica la emisión por el hash único de la clave. El secreto permanece en memoria, no se persiste en texto claro ni aparece en logs del motor, HLS público o eventos, y conserva la entrega única/rotación existente.

- Máximo una sesión no terminada por canal y un límite configurable de plataforma de cinco por defecto. PREPARING, LIVE y RECONNECT_GRACE ocupan cupo. ENDED lo libera.

- LIVE solo tras confirmación de medio reproducible; HLS para playback anónimo.

- Media produce vistas previas JPEG de emisiones LIVE/PLAYABLE en `/hls/{sessionId}/preview.jpg`: fotograma 640×360, hasta 512 KiB, renovado en segundo plano por fuente. El adaptador reutiliza la lectura HLS validada y FFmpeg con plazo de 2 s; guarda una imagen por sesión activa durante hasta tres segundos, ligada al publisher vigente. GET solo lee esa caché, no ejecuta FFmpeg, no persiste vídeo y no crea leases. ENDED responde 410; ausencia, caducidad o señal no reproducible responde 503. Fallar la captura no cambia estado LIVE ni interrumpe ingest/playback.

- Desconexión: mantener la sesión/chat por 30 s; reconexión en ventana conserva sessionId; al expirar se finaliza y luego se crea nueva sesión.

- Stop voluntario inmediato del control; el player termina los segmentos de su búfer local.

- Contar sesiones de reproducción anónimas/autenticadas; expirar heartbeat a 30 s.

- Permitir actualizar título, categoría y etiquetas durante LIVE.

### Fuera de P1

- Transcoding/selección de calidad; grabación/VOD; subtítulos; múltiples canales por cuenta.

- Ingesta no RTMP, protocolo adicional y simulcast.

### Supuestos acordados

- ADR-005 selecciona MediaMTX autogestionado y adaptador técnico Rust. Se verifican configuración/códecs, ingesta, recuperación y latencia antes del despliegue.

- La UI distingue interrupción temporal de estado OFFLINE; el contrato de medio debe informar un manifiesto HLS reproducible.

- Media adapter informa fuente conectada, playback listo y fuente perdida por `POST /internal/streaming/sessions/{sessionId}/source-connected`, `/playback-ready` y `/source-lost`; son privados y autenticados. HTTP loopback se admite solo en desarrollo sin TLS según ADR-011; con TLS habilitado las llamadas al propio proceso y entre contenedores usan HTTPS con CA y hostname verificados. Streaming deduplica por eventId, valida sourceGeneration y confirma durablemente antes del ACK.

## 5. Requisitos funcionales

- RF-017…RF-018 iniciar y asociar sesión al canal propietario.

- RF-019 metadatos obligatorios/optativos y edición durante LIVE.

- RF-020…RF-022 estados, stop y timeout/reconexión.

- RF-023…RF-025 acceso anónimo, reproducción HLS e información actual.

- RF-026 conteo de espectadores por reproducción activa.

## 6. Criterios de aceptación

- CA-01 — RTMP válido sin título o categoría no obtiene sesión; metadata completa inicia PREPARING y solo medio reproducible pasa a LIVE/PLAYABLE. Si no logra playback dentro de 30 s desde la autorización RTMP, pasa a ENDED/OFFLINE y libera el slot. Reintento de la misma autorización con ingestAttemptId devuelve sessionId/generaciones originales sin reservar otro slot.

- CA-02 — intento de segunda fuente en un canal con una sesión PREPARING, LIVE o RECONNECT_GRACE se rechaza; la plataforma respeta el límite configurado de sesiones no terminadas, con cinco por defecto.

- CA-03 — desde que el espectador solicita reproducir hasta el primer frame visible transcurren como máximo 5 s en el perfil de red/carga normal documentado por SPEC-13; el umbral es máximo, no percentil. Una pausa de cinco segundos no provoca error de reproducción; al reanudar se consume el búfer local disponible y, si se agotó o el punto pausado salió de la ventana HLS, se retoma desde una posición disponible de la señal.

- CA-04 — pérdida de fuente pone la misma sesión en `RECONNECT_GRACE` durante 30 s; el estado de ciclo sigue activo, availability=RECONNECTING, Channel lo muestra como LIVE · reconectando, Discovery no lo ofrece en resultados reproducibles y Chat conserva lectura/escritura. Core obtiene de Streaming el timeline vigente por mensaje y lo incluye en el contexto autorizado; un mensaje cercano al segundo 29 se valida contra ese estado. Una reconexión gana solo si MediaPlaybackReady se valida antes del deadline; al medir `elapsed >= 30 s` desde la pérdida con reloj monotónico gana la finalización, transición atómica a ENDED/OFFLINE y callback tardío se ignora. Retorno posterior requiere sessionId nuevo.

- CA-05 — stop del propietario finaliza la sesión inmediatamente y los cambios de estado llegan a consultas en 5 s. El player conserva y consume los segmentos ya descargados antes de mostrar la finalización; también permite reanudar ese búfer si estaba pausado. No descarga nuevos segmentos ni mantiene leases después de ENDED.

- CA-06 — cambio de metadatos durante LIVE aparece tras confirmación en canal y Discovery dentro de la frescura definida; categoría una, tags 0–5.

- CA-07 — player muestra handle/nombre visible del canal, título actual y categoría actual del stream; ninguna respuesta revela email, handle de ingestión ni otros secretos.

- CA-08 — un lease por instancia de player se crea solo tras primer frame; se renueva mediante heartbeat cada 10 s, se elimina al cerrar player y expira 30 s después del último heartbeat válido. Cliente no controla viewerCount; no se requiere login.

- CA-09 — prueba de 5 emisiones y 100 espectadores concurrentes totales durante 10 minutos según el perfil reproducible SPEC-13.
- CA-10 — nuevas configuraciones y cambios explícitos de categoría/tags solo admiten IDs activos; si un valor actualmente asociado queda inactivo, un patch de título preserva esa asociación y la metadata pública conserva su último label.
- CA-11 — `viewerCount` es una estimación best-effort de leases de player vigentes, no una medida resistente a bots ni a tráfico automatizado. Discovery puede usarla para ordenar y mostrar popularidad aproximada; P1 no la usa para autorización, cobros, beneficios ni decisiones de seguridad. Antes de asignarle consecuencias económicas o de abuso, se requiere un control antiabuso fuera del alcance de P1.
- CA-12 — las tres rutas de callback validan el envelope común eventId/streamId/sessionId/streamGeneration/sourceGeneration, auth de servicio, sesión y path HLS. ACK 202 ocurre tras aceptación durable; repetir mismo eventId/payload es idempotente, reuso con payload diferente da 409 y generación vieja se ignora con 200. Timeout por intento 2 s; se reintenta timeout/408/429/5xx tras 100/250/500/1000/2000 ms y luego cada 2 s con el mismo eventId durante un máximo de 15 min desde el primer intento. Cualquier 2xx confirma ACK; 410 SESSION_ENDED cierra como callback obsoleto. 409/422 u otro 4xx permanente pasa a dead-letter y alerta. Si no llega respuesta terminal en 30 s, se alerta una vez por sesión/sourceGeneration y se sigue reintentando hasta 15 min; entonces pasa a dead-letter durable sin reintento automático. El operador vuelve a enviarla (redrive) con el mismo eventId/payload y una nueva ventana de 15 min, o la cierra tras confirmar que es irrecuperable/obsoleta; no expira automáticamente y la capacidad se fija en ADR operativo. Intentos, edad y cola se miden. PlaybackReady solo pasa a PLAYABLE tras comprobar manifiesto y segmento.
- CA-13 — Streaming calcula/versiona conteo de leases en su SQL; cambios agrupados como máximo 1/s. Publica snapshots públicos por outbox e inbox Discovery. En carga normal observación/publicación <=2 s y entrega/aplicación <=3 s, para reflejar cambios <=5 s; viewerCountFresh=false si observación supera 5 s. Discovery excluye ENDED y estado PLAYABLE no confirmado/fuera de frescura. Duplicados/versiones viejas no revierten datos; reconstrucción completa usa snapshot consistente y watermark.

## 7. Diseño técnico y datos

Streaming es servicio Rust independiente según ADR-005. Posee StreamConfig/streamId, claves de ingesta, StreamSession/sessionId, cupos, reloj, generaciones, leases y versiones en PostgreSQL privado con pooling. Core conserva Cuentas, Canales, Catálogo y Discovery. Para cada comando protegido Streaming solicita un contexto Core nuevo con identidad, propiedad y validación tipada/activa de categoría/tags presentes; usa IDs opacos y snapshots de labels/tombstones, sin FK entre bases ni permiso cacheado. Una autorización en vuelo tiene presupuesto acotado explícito en contratos.

P1 usa tres contenedores: PostgreSQL, MediaMTX y Streaming con adaptador técnico en el mismo runtime Tokio (ADR-011). El adaptador conserva base/rol y repositorio separados; comparte fallo/reinicio con Streaming. Los contratos técnicos internos usan HTTP loopback autenticado en desarrollo; el perfil persistente SPEC-13/ADR-014 usa HTTPS autenticado con CA explícita, sin contenedor adicional. MediaMTX transporta RTMP/LL-HLS; el adaptador Rust autoriza ingest y envía callbacks idempotentes con ACK durable, eventId/sourceGeneration y path HLS validado. Streaming verifica manifiesto/segmento y frame antes de LIVE. Stop confirma ENDED inmediatamente y ordena cortar la fuente. Los cupos global y por canal se reservan atómicamente en SQL.

El mismo commit conserva eventos de sesión para Chat y snapshots públicos para la proyección Discovery, con entregas independientes por consumidor. Discovery aplica en Core y combina con datos públicos locales; sus filas no autorizan comandos ni mensajes. Timeline se calcula al leer/contextualizar cada envío; no se replica como muestra periódica. Claves, secretos y datos de identidad privada nunca viajan en eventos.

P1 arranca una réplica Streaming; timers/callbacks concurren bajo bloqueo/CAS. Reinicio no extiende gracia: recuperar restante verificable o terminar. Multi-réplica necesita fencing/enrutamiento/clock probado antes de habilitar. Media no posee sesión de negocio ni permisos.

## 8. Dependencias y contratos de integración

Core publica contexto de owner/catálogo y recibe snapshots públicos en inbox; Discovery usa su proyección SQL. Core consulta estado/timeline autoritativo a Streaming para cada contexto de mensaje Chat. Streaming entrega lifecycle a Chat y recibe señales Media. Web usa GraphQL Core, API Streaming y HLS Media; integration conecta extremos/proxy y verifica contratos después de desarrollo del módulo.

## 9. Decisiones y preguntas abiertas

**Decisiones:** un streamId/configuración persistente por canal; nueva sessionId por emisión; RTMP/HLS, LIVE solo al confirmar playback, auto-start tras metadata, PREPARING máximo 30 s, cinco sesiones no terminadas por defecto, estado/disponibilidad separados, gracia 30 s, lease por player/expiración 30 s; máximo 5 s al primer frame según RNF-012. Rust/SQLx/PostgreSQL y MediaMTX/LL-HLS aceptados en ADR-005.

**Abierto:** no hay preguntas de producto bloqueantes. ADR-005 fija la frontera y tecnología. La entrega durable y capacidad DLQ del adaptador se definen en la [ADR de callbacks Media](../../services/streaming/docs/adr/0001-media-callback-delivery.md); la aceptación de recuperación y latencia se rige por los criterios de esta SPEC y SPEC-13.

## 10. Verificación

- Probar la máquina de estados con video real: PREPARING de hasta 30 s y pérdida de fuente a los 29, 30 y 31 s.
- Comprobar callbacks duplicados, sourceGeneration antigua y ACK perdido, junto con reservas concurrentes de cupos.
- Validar metadatos y el contexto Core de catálogo y propietario.
- Medir un máximo de 5 s al primer frame HLS y ejecutar cien reproductores con sus leases durante diez minutos.
- Reiniciar Streaming y verificar que no concede una nueva gracia.
- Probar la proyección Discovery con duplicados, desorden, atraso y reconstrucción.
- Medir la línea temporal Streaming que recibe Chat mediante el contexto Core.

## 11. Esfuerzo, riesgos y consecuencias

**Esfuerzo:** L. Los riesgos principales son la latencia HLS, la compatibilidad de códecs y OBS,
las diferencias entre el estado del medio y el de la API, el consumo de recursos al llegar al
quinto stream y la exposición de claves de emisión.

La entrega se limita a las capacidades de P1. Las opciones de calidad, VOD y subtítulos
requieren trabajo en fases posteriores.

## Perfil de varios orígenes C5

Un balanceador TCP recibe todas las conexiones RTMPS por la misma URL. Streaming
admite la publicación en el origen autenticado si dispone de cupo. HLS y fin de
emisión usan la asignación de la generación vigente. Si OBS reconecta a otro origen
en la ventana de gracia, conserva el `sessionId` y reclama una generación de fuente
nueva con cupo en ese origen. Drenar un origen detiene las admisiones y deja las
conexiones establecidas hasta su cierre. El caso de aceptación abre seis publicaciones
con una sola URL, verifica HLS y reconexión cruzada, y reproduce en VOD la grabación
del nodo adicional.
Consulta [ADR-037](../adr/ADR-037-origenes-mediamtx.md) y el [perfil Kubernetes](../../infra/media/origin-pool/README.md).

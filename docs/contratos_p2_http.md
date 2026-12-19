# Contratos HTTP y WebSocket de P2

La fuente estructural [contracts/p2.json](../contracts/p2.json) hereda schemas de
[p1.json](../contracts/p1.json) y concreta Recuperación (RF-004), Subtítulos VOD y consulta de
calidades live (RF-028), VOD, timeline, transferencia privada y agregados canal/VOD/exploración.
Las operaciones identifican su estado implementado o contract-only; las demás familias conservan
su diseño documental hasta incorporar schemas.
[SPEC-10](spec-p2/spec_10_contracts.md) define mantenimiento y validación. El inventario de rutas
describe interfaces; la implementación y las pruebas de cada proveedor se acreditan por separado.
Cada operación tiene auth, timeout, idempotencia, consumidor, errores y SPEC en la fuente.

La consulta `p2.streaming.renditions` tiene una implementación inicial documentada en
[SPEC-04](spec-p2/spec_04_stream.md): 200 con las variantes anunciadas por el medio y sus
playlists con segmentos; 404 para sesión inexistente; 503 si no es reproducible o el medio no
permite obtener metadatos completos; 504 al agotar dos segundos. Éxito y error usan `no-store`.
Esto no acredita la ingesta ni sincronización real de cuatro calidades (P2-08).

`p2.streaming.channel-access` entrega owner/estado/versión actual para un canal al servicio
Streaming por el listener privado Core. No acepta credenciales públicas ni la credencial limitada
a catálogo. El presupuesto total es un segundo y no se cachean autorizaciones.

`p2.gateway.explore` acepta `P2ExploreQuery`: conserva los filtros y el cursor VOD, y añade
`liveCursor`, `channelCursor` y `searchChannels` para consultas Discovery independientes.

En el despliegue P4, Caddy entrega todo el tráfico web admitido a un Gateway. Las rutas de las
APIs, los métodos y los esquemas públicos se conservan. El identificador de solicitud permite
relacionar la petición de borde con la réplica que la atiende. [ADR-033](adr/ADR-033-balanceo-gateway.md)

## Reglas comunes

IDs opacos; timestamps UTC; enteros interoperables hasta 9007199254740991. JSON ordinario limitado
a 16 KiB. Listas aceptan limit de 1 a 50 y cursor opaco ligado a usuario/filtros. Cursor vencido
se rechaza; no se interpreta como lista vacía. Los recursos binarios tienen sus propios límites.
Los query params se validan contra el schema indicado y se rechazan claves ajenas.

La identidad procede de la sesión Core: cookie/CSRF web o Bearer móvil; las credenciales de servicio
no son credenciales de usuario. En rutas privadas se valida el servicio y su permiso antes del
payload. X-Session-Credential solo existe entre servicios autenticados y nunca se acepta del público.
Si una ruta requiere sesión, una credencial inválida produce 401; una autoridad caída, 503.

Mutaciones requieren Idempotency-Key salvo la semántica base explícita. La clave se liga al
principal, operación y fingerprint: repetir recupera resultado; cambiar payload da conflicto.
expectedVersion o If-Match también protege concurrencia, no sustituye idempotencia. La ventana de
retención debe cubrir los reintentos del consumidor y se documenta por dueño antes de integrar.
Los POST de contexto/destinatarios son lecturas, no comandos. Login no se reintenta automáticamente.

Errores usan `Error` base: code, message, requestId y fieldErrors opcional. 400/422 validación,
401 identidad, 403 permiso, 404 inexistente/no visible, 409 versión/idempotencia, 410 cursor o
contenido expirado/retirado cuando corresponda, 429 cuota, 503 dependencia y 504 plazo agotado.
La respuesta no contiene stack, SQL, secretos ni información privada de otra cuenta.

## Inventario de operaciones nuevas o ampliadas

| ID | Método y ruta | Proveedor | Entrada | Éxito | Autenticación |
| --- | --- | --- | --- | --- | --- |
| `p2.identity.mobile-login` | POST `/api/identity/mobile-sessions` | Core | LoginRequest | 200 P2NativeLogin | public |
| `p2.identity.mobile-logout` | DELETE `/api/identity/mobile-sessions/current` | Core | — | 204 sin cuerpo | opaque-session-if-present |
| `p2.identity.recovery-request` | POST `/api/identity/recovery-requests` | Core | P2RecoveryRequest | 202 P2RecoveryAccepted | public |
| `p2.identity.recovery-confirm` | POST `/api/identity/recoveries/confirm` | Core | P2RecoveryConfirm | 204 sin cuerpo | public |
| `p2.channels.follow` | PUT `/api/channels/{channelId}/followers/me` | Core | — | 200 P2Follow | session |
| `p2.channels.unfollow` | DELETE `/api/channels/{channelId}/followers/me` | Core | — | 200 P2Follow | session |
| `p2.channels.follow-state` | GET `/api/channels/{channelId}/followers/me` | Core | — | 200 P2Follow | session |
| `p2.channels.followed` | GET `/api/me/followed-channels` | Core | —; query P2PageQuery | 200 P2FollowPage | session |
| `p2.channels.recipients` | POST `/internal/core/notification-recipients` | Core | P2RecipientsRequest | 200 P2Recipients | service:notifications |
| `p2.access.context` | POST `/internal/core/access-context` | Core | P2AccessRequest | 200 P2AccessContext | service:limited-operation |
| `p2.recording.preference-get` | GET `/api/channels/{channelId}/vod-settings` | Core | — | 200 P2Autopublish | session |
| `p2.recording.preference-put` | PUT `/api/channels/{channelId}/vod-settings` | Core | P2AutopublishUpdate | 200 P2Autopublish | session |
| `p2.watch-parties.create` | POST `/api/watch-parties` | Core | P2WatchPartyCreate | 201 P2WatchParty | session |
| `p2.watch-parties.get` | GET `/api/watch-parties/{partyId}` | Core | — | 200 P2WatchParty | session |
| `p2.watch-parties.join` | POST `/api/watch-parties/join` | Core | P2WatchPartyJoin | 200 P2WatchParty | session |
| `p2.watch-parties.add-source` | POST `/api/watch-parties/{partyId}/streams` | Core | P2WatchPartySourceAdd | 201 P2WatchParty | session |
| `p2.watch-parties.remove-source` | DELETE `/api/watch-parties/{partyId}/streams/{streamId}` | Core | — | 200 P2WatchParty | session |
| `p2.watch-parties.rotate-code` | POST `/api/watch-parties/{partyId}/access-code/rotate` | Core | — | 200 P2WatchParty | session |
| `p2.watch-parties.close` | POST `/api/watch-parties/{partyId}/close` | Core | — | 200 P2WatchParty | session |
| `p2.streaming.renditions` | GET `/api/streams/sessions/{sessionId}/renditions` | Streaming | — | 200 P2Renditions | public |
| `p2.vod.list` | GET `/api/vods` | VOD | —; query P2VodQuery | 200 P2VodPage | public |
| `p2.vod.mine` | GET `/api/me/vods` | VOD | —; query P2VodQuery | 200 P2VodPage | session |
| `p2.vod.get` | GET `/api/vods/{vodId}` | VOD | — | 200 P2Vod | public |
| `p2.vod.owner-get` | GET `/api/me/vods/{vodId}` | VOD | — | 200 P2Vod | session |
| `p2.vod.patch` | PATCH `/api/vods/{vodId}` | VOD | P2VodPatch | 200 P2Vod | session |
| `p2.vod.publish` | POST `/api/vods/{vodId}/publication` | VOD | P2VersionCommand | 200 P2Vod | session |
| `p2.vod.delete` | DELETE `/api/vods/{vodId}` | VOD | — | 202 P2Accepted | session |
| `p2.vod.timeline` | GET `/api/vods/{vodId}/timeline` | VOD | — | 200 P2Timeline | public |
| `p2.vod.thumbnail` | GET `/api/vods/{vodId}/thumbnail` | VOD | — | 200 JPEG, hasta 640×360 / 512 KiB | public-if-readable; owner draft |
| `p2.vod.media` | GET `/vod-media/{vodId}/{assetPath}` | VOD | — | 200 Binary, 206 Binary | public |
| `p2.chat.replay` | GET `/api/chat/vods/{vodId}/messages` | Chat | —; query P2ReplayQuery | 200 P2ReplayPage | public-if-readable |
| `p2.chat.delete-message` | DELETE `/api/chat/sessions/{sessionId}/messages/{messageId}` | Chat | — | 200 P2ChatRemoval | session |
| `p2.chat.block` | PUT `/api/chat/channels/{channelId}/blocks/{userId}` | Chat | P2ChatBlockCommand | 200 P2ChatBlock | session |
| `p2.chat.unblock` | DELETE `/api/chat/channels/{channelId}/blocks/{userId}` | Chat | — | 200 P2ChatBlock | session |
| `p2.chat.block-get` | GET `/api/chat/channels/{channelId}/blocks/{userId}` | Chat | — | 200 P2ChatBlock | session |
| `p2.chat.delete-user-messages` | POST `/api/chat/channels/{channelId}/message-removals` | Chat | P2ChatRemovalCommand | 202 P2ChatModerationOperation | session |
| `p2.chat.moderation-context` | POST `/internal/core/chat/moderation-context` | Core | P2ChatModerationContextRequest | 200 P2ChatModerationContext | service:chat |
| `p2.notifications.list` | GET `/api/notifications` | Notificaciones | —; query P2PageQuery | 200 P2NotificationPage | session |
| `p2.notifications.read` | PUT `/api/notifications/{notificationId}/read` | Notificaciones | — | 200 P2Notification | session |
| `p2.notifications.preferences-get` | GET `/api/notifications/preferences` | Notificaciones | — | 200 P2Preferences | session |
| `p2.notifications.preferences-put` | PUT `/api/notifications/preferences` | Notificaciones | P2MediumPreferences | 200 P2Preferences | session |
| `p2.notifications.channel-get` | GET `/api/notifications/channels/{channelId}/preference` | Notificaciones | — | 200 P2ChannelPreference | session |
| `p2.notifications.channel-put` | PUT `/api/notifications/channels/{channelId}/preference` | Notificaciones | P2ChannelPreferences | 200 P2ChannelPreference | session |
| `p2.notifications.device-put` | PUT `/api/notifications/devices/{installationId}` | Notificaciones | P2DeviceRegister | 200 P2Device | session |
| `p2.notifications.device-delete` | DELETE `/api/notifications/devices/{installationId}` | Notificaciones | — | 204 sin cuerpo | session |
| `p2.recovery.delivery-claim` | POST `/internal/core/recovery-deliveries/{recoveryId}/claim` | Core | P2RecoveryClaim | 200 P2RecoveryDelivery | service:recovery-email |
| `p2.recovery.delivery-result` | PUT `/internal/core/recovery-deliveries/{recoveryId}/result` | Core | P2DeliveryResult | 204 sin cuerpo | service:recovery-email |
| `p2.gateway.explore` | GET `/api/screens/explore` | Gateway | —; query P2VodQuery | 200 P2ExploreScreen | public |
| `p2.gateway.channel` | GET `/api/screens/channels/{handle}` | Gateway | — | 200 P2ChannelScreen | public |
| `p2.gateway.watch` | GET `/api/screens/watch/{streamId}` | Gateway | — | 200 P2WatchScreen | public |
| `p2.gateway.vod` | GET `/api/screens/vods/{vodId}` | Gateway | — | 200 P2VodScreen | public |
| `p2.admin.users` | GET `/api/admin/users` | Core | —; query P2PageQuery | 200 P2AccountAdminPage | administrator |
| `p2.admin.channels` | GET `/api/admin/channels` | Core | —; query P2PageQuery | 200 P2ChannelAdminPage | administrator |
| `p2.admin.account-status` | PUT `/api/admin/users/{userId}/status` | Core | P2AccountStatusCommand | 200 P2AccountAdmin | administrator |
| `p2.admin.content-removal` | POST `/api/admin/content-removals` | Gateway | P2RemovalCommand | 202 P2Accepted | administrator |
| `chat.history` (P1, ampliada) | GET `/api/chat/sessions/{sessionId}/messages` | Chat | — | 200 ChatHistory con forma P2ChatHistory | public |
| `p2.vod.operation-status` | GET `/api/vods/operations/{operationId}` | VOD | — | 200 P2OperationStatus | session |
| `p2.chat.operation-status` | GET `/api/chat/channels/{channelId}/moderation-operations/{operationId}` | Chat | — | 200 P2ChatModerationOperation | session |
| `p2.streaming.operation-status` | GET `/api/streams/operations/{operationId}` | Streaming | — | 200 P2OperationStatus | session |
| `p2.recording.preference-internal` | GET `/internal/core/channels/{channelId}/vod-settings` | Core | — | 200 P2Autopublish | service:streaming-recording-settings |

Las rutas base no reemplazadas conservan contratos P1 detrás del Gateway. La operación de historial
live se amplía con moderationVersion. La entrega HTTP de eventos a Chat/Discovery se retira; sus
consultas de contexto y reconstrucción continúan síncronas.

## Agregados de pantalla

`P2ChannelScreen`: canal esencial, live, vods y follow. `P2ExploreScreen`: Discovery y VOD.
`P2WatchScreen`: emisión esencial, canal y rendiciones. `P2VodScreen`: VOD esencial, canal y mapping.
Los agregados no contienen una conexión WS, historial completo ni bytes de video.

En `P2WatchScreen` la emisión pública y, si existe `sessionId`, su sesión son esenciales y deben
coincidir en emisión, canal y generación; si no, 503. `session` es null sin sesión. Las rendiciones
solo se consultan con emisión y sesión PLAYABLE; en otro caso la sección es `EMPTY`. Un canal
confirmado inexistente, incluido el de un propietario suspendido, da 404 a toda la pantalla; un
fallo de Core deja `channel` UNAVAILABLE. Las lecturas de Streaming y Discovery no llevan identidad;
Core y VOD reciben solo `stream_session` o Authorization de la solicitud en curso. Como Core solo
introspecta Bearer en rutas públicas, una credencial presentada en watch se comprueba con
`profile.self`: 401/403 se devuelven a toda la pantalla y nunca se trata como visitante.

Una sección contiene una sola alternativa:

```json
{"status":"AVAILABLE","data":{"items":[],"nextCursor":null}}
```

```json
{"status":"UNAVAILABLE","error":{"code":"VOD_UNAVAILABLE","requestId":"req_fixture","retryable":true}}
```

`EMPTY` representa ausencia confirmada; `DENIED`, falta de permiso o identidad para esa sección;
`UNAVAILABLE`, dependencia fallida. AVAILABLE puede incluir una página vacía conforme al tipo;
el cliente no transforma UNAVAILABLE en ausencia. No hay `data` junto al error. `meta.partial`
es true si hay alguna sección UNAVAILABLE. Un seguimiento anónimo DENIED no implica caída.

La inexistencia del recurso esencial da 404; no poder comprobarlo da 503. Un canal suspendido usa
su estado de indisponibilidad y no entrega URLs de live/VOD. Un recurso VOD restringido no se
presenta como reproducible. Los agregados dependen del solicitante y usan Cache-Control: no-store.

## Sesión nativa y recuperación

Login móvil recibe LoginRequest y devuelve accessToken opaco, tokenType=Bearer, userId y expiresAtUtc.
La credencial solo aparece en esa respuesta TLS/no-store y en su transporte autenticado posterior.
Mantiene la misma vida fija de 24 h, expiración y revocación de Core; no hay refresh token nuevo.
Core implementa ambas operaciones. Login no emite Set-Cookie; logout sin credencial o con una ya
revocada devuelve 204. Ambas conservan las cuotas/autoridad de Cuentas y no exigen Idempotency-Key.
Authorization acepta una sola credencial Bearer opaca de 43 caracteres base64url, sin padding;
combinarla con la cookie de sesión o enviar un esquema inválido produce 401 AUTH_REQUIRED.

La exención CSRF nativa exige ausencia de Cookie y Origin. Se aplica al Bearer válido y a POST
mobile-sessions, registrations, recovery-requests, recoveries/confirm y DELETE mobile-sessions/current.
Registro y recuperación conservan Idempotency-Key. Con Cookie u Origin se mantiene CSRF web.

La solicitud recibe `{email}` y devuelve 202 con `P2RecoveryAccepted.message` uniforme.
Confirmar recibe `{recoveryToken,newPassword}` y devuelve 204 sin cuerpo. El token opaco de
256 bits es de un uso y vence a los 30 minutos; una solicitud nueva invalida los anteriores.
Core consume token, cambia hash y revoca sesiones en una transacción. Token usado, vencido o
manipulado devuelve 422 RECOVERY_INVALID, sin distinguir la causa. Payload inválido devuelve
400 VALIDATION_ERROR. Ambos endpoints conservan CSRF para navegador y Cache-Control: no-store.

La política [ADR-017](adr/ADR-017-recuperacion-de-credenciales.md) fija tres solicitudes nuevas
por dirección normalizada/hora y diez operaciones por IP/15 minutos, incluyendo confirmaciones.
Direcciones inexistentes consumen las mismas cuotas. Un exceso devuelve 429 RATE_LIMITED con
Retry-After conservador de 3600 segundos para solicitud y 900 para confirmación. Idempotency-Key
UUID conserva el resultado 24 horas; repetir la misma clave con otro contenido da 409.

El job de correo contiene recoveryId/deliveryId. El consumidor de Notificaciones, con la
identidad lógica `recovery-email`, credencial exclusiva y acceso al listener privado, pide
claim con `{deliveryId,attempt}`; el intento va de
1 a 2147483647, monotónico incluso tras redrive; el presupuesto de transporte sigue siendo
cuatro intentos por ciclo operativo (ADR-016). Core valida la pareja autorizada antes de devolver `P2RecoveryDelivery`: identificadores,
intento, recipient, resetUrl y expiresAtUtc. Una pareja desconocida da 404; material vencido,
invalidado o eliminado da 410. La URL se deriva del origen configurado, nunca del Host recibido.

El resultado recibe `{deliveryId,attempt,status}` con DELIVERED, RETRYABLE_FAILURE,
PERMANENT_FAILURE o UNKNOWN. Un intento anterior no sobrescribe uno posterior; el estado terminal
no se reemplaza por un fallo tardío. El siguiente claim requiere el resultado reintentable del
intento anterior. Repetir claim no genera otra recuperación ni extiende el vencimiento. Claim y
result son idempotentes, usan no-store y rechazan campos ajenos. DELIVERED, PERMANENT_FAILURE y
UNKNOWN eliminan el material reversible; el hash de confirmación conserva su vigencia original.
El material temporal se protege con AES-256-GCM según ADR-017 y no aparece en broker ni logs.
El nombre de servicio es un permiso del contrato y no exige un contenedor o runtime específico.
Cuentas implementa estas cuatro operaciones y publica el trabajo; el consumo de la cola,
almacenamiento de intentos, configuración SMTP y envío están implementados en Notificaciones
según ADR-020. La aceptación integrada de RF-004 se acredita por separado: la respuesta 202
confirma la solicitud, sin acreditar entrega de correo.

## Seguimiento y destinatarios

PUT/DELETE operan sobre el usuario de la sesión. No-op conserva versión y no publica otro cambio.
El snapshot privado de destinatarios conserva snapshotId/capturedAtUtc en todas sus páginas y
solo devuelve userId/followVersion, no emails. Cursor ligado a otro canal/snapshot se rechaza.
La preferencia de autopublicación se conserva autoritativamente en Core según ADR-022;
no existen dos autoridades para el mismo valor. Streaming consulta la preferencia por el
endpoint privado limitado al reservar una nueva sesión, sin depender de una cookie del
encoder, y conserva esa copia también tras reconexión. Fallar la consulta no equivale a true.

## VOD, operaciones asíncronas y acceso

Listado público solo contiene grabaciones READY/PUBLISHED/disponibles; el listado propio incluye
borradores y procesamiento. Lectura pública de borrador o eliminado no entrega su objeto. PATCH
requiere campo editable y expectedVersion. Publicar exige medio completo validado y propietario.
DELETE retira visibilidad antes de limpiar: 202 significa limpieza pendiente, no acceso vigente.

`P2Accepted` devuelve operationId, status y statusUri del dueño del trabajo. VOD, Chat y Streaming
ofrecen consultas de estado de su dueño; VOD implementa `P2OperationStatus` para propietario/solicitante. Gateway retransmite el statusUri y no
mantiene una base global de jobs. FAILED no republica contenido ni habilita un recurso retirado.
Errores de consulta de estado no se convierten en COMPLETED.

El medio se sirve por `/vod-media/{vodId}/{assetPath}` con S3 privado y control de disponibilidad.
La autorización actual y el contrato de suspensión de P2-17 cubren manifiestos, segmentos, pistas
y replay. Range/206, MIME y cancelación se preservan; el timeout JSON no corta una reproducción
larga. `assetPath` se resuelve contra el inventario del VOD, sin traversal ni URLs arbitrarias.

## Chat, bloqueos y replay

Las reglas están en [ADR-024](adr/ADR-024-chat-redis-postgresql-replay-moderacion.md).

**Bloqueo por canal.** `TEMPORARY` exige una duración fija (`PT10M`, `PT1H`, `PT24H`, `P7D`) y
el servidor calcula `expiresAtUtc`. `PERMANENT` no admite duración. Gana la última escritura y
`version` crece en cada cambio. Retirar el bloqueo no borra mensajes, y bloquearse a uno mismo
devuelve 422. Solo modera la cuenta propietaria, confirmada por Core en cada operación
(`p2.chat.moderation-context`); un tercero recibe 403 `CHANNEL_FORBIDDEN`.

**Seguridad de las mutaciones.** Requieren cookie de sesión, Origin permitido, doble envío CSRF
(`XSRF-TOKEN` = `X-XSRF-TOKEN`) e `Idempotency-Key` UUID con resultado retenido 24 h.

**Borrado por usuario.** `P2ChatRemovalCommand` abarca solo la emisión indicada, que debe
pertenecer al canal, hasta el sequence observado al aceptar la orden. Responde 202 con la
operación `COMPLETED` y su `statusUri`.

**Replay.** Exige 0 ≤ fromMs < toMs, una ventana de hasta 300 000 ms del video y limit 1..50 (20
por defecto); un parámetro desconocido o repetido es 400. En cada página Chat pide a VOD
`p2.vod.replay-context` con la credencial del espectador (cookie o un Bearer; ambos a la vez es
401). Un VOD que esa credencial no puede leer es 404; si VOD no responde, 503
`REPLAY_UNAVAILABLE` y el video sigue. Los huecos conocidos se compactan y los mensajes se agrupan
en la unión manteniendo la secuencia original (ADR-022). Los mensajes retirados no se entregan. El
cursor se liga a vodId, ventana y `mappingVersion` y avanza por `sequence`; si el mapping cambió
responde 410 y se pide la ventana sin cursor. Un cursor de otra ventana es 400.

WebSocket mantiene `/realtime/chat/sessions/{sessionId}`. Navegador: cookie y Origin permitido;
nativo: Authorization Bearer en Upgrade, sin token en query ni Origin inventado. Identidades
contradictorias en cookie/Bearer se rechazan. La autenticación del Upgrade no sustituye la
verificación de cada mensaje nuevo mediante contexto Core.

Se conservan ready/status/send/accepted/created/error de P1. El historial añade
`moderationVersion` y `removedMessages` (`P2ChatHistory`): las marcas de los mensajes retirados
dentro de la misma ventana. El frame `message.removed` (`P2ChatMessageRemovedFrame`) identifica
mensaje, secuencia y versión, sin texto. El retiro es terminal y el cliente no repone el texto al
recibir un `message.created` atrasado. Un envío bloqueado recibe `error` con `CHAT_BLOCKED`,
`blockMode` y, si es temporal, `blockedUntilUtc` (`P2ChatBlockedError`).

## Notificaciones y administración

Preferencias, leído y dispositivos se obtienen del principal, nunca de un userId aportado por el
cliente. installationId del path y body deben coincidir. Una instalación se vincula a una cuenta;
logout/cambio de usuario retira la asociación anterior. Tokens de proveedor no aparecen en lectura
pública ni logs. La provisión push real permanece en P2-13.

Los tres endpoints Core administrativos, el contexto privado de acceso y la retirada VOD por
Gateway están implementados; las retiradas de otros tipos conservan sus dependencias. GET users/channels acepta limit 1…50 (20 por defecto)
y cursor firmado de cinco minutos ligado a actor/listado; claves query ajenas dan 400 y cursor
inválido/vencido da 410 CURSOR_INVALID. La paginación por ID no ofrece snapshot entre páginas.
Todas las respuestas exitosas usan no-store. Visitante: 401 SESSION_REQUIRED; usuario ordinario:
403 ADMIN_REQUIRED. No se exponen email, hashes, credenciales ni motivos en los listados.

PUT account-status exige cookie/CSRF e Idempotency-Key UUID, status ACTIVE/SUSPENDED,
expectedVersion entero 0…9007199254740990 y motivo no blanco de hasta 500 caracteres.
No admite campos adicionales. Responde 404 ACCOUNT_NOT_FOUND, 409 ACCOUNT_VERSION_CONFLICT
o 409 IDEMPOTENCY_KEY_REUSED. La clave se liga al actor; se compara objetivo/estado/versión/motivo
recortado. La repetición devuelve el resultado original y no vuelve a auditar. Una orden sin
cambio real se audita sin incrementar versión ni emitir evento. Auditoría y resultados se
conservan sin limpieza automática. Reactivar no restaura sesiones revocadas.

Las operaciones administrativas requieren rol provisionado y motivo; accountVersion/expectedVersion
resuelven concurrencia. La retirada se enruta al dominio según resourceType. El Gateway no confirma
aceptación si ese dominio no la persistió. Suspensión no borra datos ni republica al reactivar.

## Watch parties

Salas privadas en Core ([SPEC-21](spec-p2/spec_21_watch_party.md), [ADR-025](adr/ADR-025-watch-parties-en-core.md)). La sesión es la de Core (cookie y CSRF web, o Bearer nativo) y toda mutación lleva `Idempotency-Key` (`400 IDEMPOTENCY_KEY_REQUIRED` o `IDEMPOTENCY_KEY_INVALID`).
Crear devuelve `201 P2WatchParty` con `accessCode` una sola vez; el resto de lecturas lo devuelve nulo y el servidor solo guarda su SHA-256. Entrar (`POST /api/watch-parties/join`) exige cuenta y código: un código malformado o desconocido y una sala ajena responden igual, `404 WATCH_PARTY_NOT_FOUND`. Solo el propietario añade, retira, rota el código y cierra; un miembro recibe `403 WATCH_PARTY_FORBIDDEN`.

Una sala admite hasta 4 fuentes (`409 WATCH_PARTY_FULL`), sin duplicados (`409 STREAM_ALREADY_IN_PARTY`), y solo se añade una emisión `LIVE`, `PLAYABLE` y fresca de un canal publicado (`409 STREAM_NOT_LIVE`, `404 STREAM_NOT_FOUND`); si Streaming no responde, añadir falla con `503 STREAMING_UNAVAILABLE`. Una sala `CLOSED` responde `409 WATCH_PARTY_CLOSED` a todo cambio, no lista fuentes y no entrega sesiones.

`P2WatchPartySource.state` (`PLAYABLE`, `RECONNECTING`, `OFFLINE`, `ENDED`, `SUSPENDED`, `UNKNOWN`) se lee de Streaming en cada consulta, en paralelo y con plazo propio. Solo `PLAYABLE` trae `sessionId`; un estado no fresco o sin respuesta es `UNKNOWN` y nunca se presenta como en vivo. Un canal suspendido deja de publicarse: su fuente pasa a `SUSPENDED` sin canal ni metadatos y el resto conserva su estado. Repetir una mutación con la misma clave devuelve la sala sin repetir el efecto ni mostrar otra vez el código (el propietario lo rota si lo perdió); la misma clave con otra carga responde `409 IDEMPOTENCY_CONFLICT`. La retención es de 24 horas.

## Interfaces aún bloqueadas

Con Watch parties cerrada por ADR-025, `contracts/p2.json.pendingInterfaces` queda sin entradas.
Subtítulos tiene proveedor VOD y controles Web; quedan pendientes reproducción audiovisual y móvil.
P2-10/11/17 identifican la aceptación pendiente de Chat y propagación transversal; las tablas de diseño por sí solas
no demuestran schemas completos ni endpoints disponibles.

## Subtitulos VOD

SPEC-22 y ADR-018 definen carga por propietario, exclusivamente sobre VOD. Fuente neutral:
`contracts/p2.json.operations` y schemas P2Subtitle*. Cada operación declara proveedor VOD,
consumidores Web/móvil y status=implemented. El tiempo máximo propuesto es 10 s; el cliente
no transforma un timeout en éxito ni reintenta una mutación con una clave nueva.

| ID | Método y ruta | Entrada | Éxito | Permiso |
| --- | --- | --- | --- | --- |
| p2.subtitles.upload | POST `/api/vods/{vodId}/subtitles` | multipart: metadata y file | 201 P2SubtitleTrack | Propietario activo |
| p2.subtitles.list | GET `/api/vods/{vodId}/subtitles` | P2SubtitleQuery | 200 P2SubtitlePage | Lectura vigente del VOD o propietario activo |
| p2.subtitles.read | GET `/vod-media/{vodId}/subtitles/{trackId}.vtt` | — | 200 bytes UTF-8, text/vtt | Igual comprobación de lectura |
| p2.subtitles.delete | DELETE `/api/vods/{vodId}/subtitles/{trackId}` | If-Match e Idempotency-Key | 204 sin cuerpo | Propietario activo |

IDs de path opacos de 1–128 caracteres `[A-Za-z0-9_-]`; query ajeno se rechaza. En listado limit
1…50 (20 por defecto), cursor firmado/opaco ligado a principal o público, vodId, filtro de
disponibilidad, mapping y revisión del listado. Orden por trackId. Vencido/cambiado: 410;
el cliente vuelve a la primera página. Cursores duran 5 min y no eluden revocación de permisos.
No se mezclan VOD ni IDs repetidos en una página. Se devuelven únicamente pistas READY vigentes.

Multipart contiene exactamente una parte metadata (application/json, ≤16 KiB) y una parte file
(text/vtt, ≤1 MiB). Cuerpo completo ≤1 114 112 bytes para acotar también delimitadores/cabeceras.
Nombre de archivo no determina identidad, idioma, ruta ni MIME de respuesta. Metadata estricta:
language, label y expectedMappingVersion; no acepta propietario, URL, duración ni ruta S3.
VOD obtiene duración/mapping/propiedad autoritativos; valida el perfil y confirma el objeto
antes de asociarlo, revalidando permiso y mapping al confirmar. Una carrera con retirada o
suspensión no publica una pista nueva. Un objeto huérfano queda para limpieza recuperable.

Cada carga crea trackId inmutable y trackVersion=1; el contentPath coincide exactamente con
vodId/trackId y se resuelve contra el inventario. No se almacenan links arbitrarios del cliente.
Retirar requiere `If-Match: "1"` (versión vigente) y conserva tombstone con versión incrementada.
Precondición ausente: 428; versión diferente: 412. La retirada deshabilita lectura/listado antes
de devolver 204. La limpieza de objetos es posterior, durable e idempotente; el proveedor debe
exponer su estado operativo al integrar. Una respuesta 204 no afirma que S3 ya borró los bytes.

Mutaciones requieren Idempotency-Key UUID y `X-XSRF-TOKEN` para cookie. El resultado se liga al actor,
operación, VOD, metadata y hash SHA-256 de los bytes originales; DELETE incluye trackId/If-Match.
Repetir el mismo comando devuelve su resultado original sin duplicar pistas ni retiradas;
cambiarlo con la misma clave da 409 IDEMPOTENCY_KEY_REUSED. Se conserva al menos 24 h, plazo
que debe ratificarse con consumidores. Revalidar identidad/acceso antes de devolver resultados
guardados. Retención de idempotencia no concede acceso a bytes retirados. Tras timeout de carga,
el cliente conserva clave y archivo para reintentar; pasado el plazo, consulta antes de otra carga.

Errores Error base: 400 estructura, 401 sesión inválida, 403 no propietario, 404 no visible o
inexistente, 409 mapping cambiado/idempotencia, 410 cursor inválido o pista retirada accesible
al propietario, 413 tamaño, 415 MIME, 422 perfil/timing (fieldErrors.file), 429 cuota y 503/504
dependencia/plazo. El reader devuelve errores JSON, no un WebVTT vacío que parezca éxito.
No se filtra contenido privado: para visitantes, borrador/restringido/retirado es 404.

Todas estas respuestas usan Cache-Control: no-store; reader añade Content-Type: text/vtt y
X-Content-Type-Options: nosniff. No necesita Range: devuelve la pista completa acotada. Cada
petición de pista revalida acceso en Core y mapping local según ADR-022.
Las URLs no van directamente a S3. Esto no revoca texto previamente descargado por el usuario.

Las lecturas públicas de imágenes de perfil/canal conservan su forma P1, pero verifican que
la referencia pertenezca a una cuenta ACTIVE. Avatar y portada suspendidos o no referenciados
devuelven 404; las respuestas legibles llevan `Cache-Control: no-store, private`. Suspender
no borra objetos y reactivar vuelve a habilitar las referencias actuales.

## Auditoría de seguridad P3

GET `/api/admin/audit-events` (Core) requiere sesión ADMIN activa; 401 visitante, 403 usuario
común, 503 dependencia no disponible. Core consulta GET `/internal/audit/events` (Audit) con
X-Service-Name=core, X-Service-Token dedicado y X-Audit-Actor obtenido de la sesión validada.
Filtros: actorId/targetId/action/outcome/producer/requestId/from/to/cursor/limit. Desde inclusivo,
hasta exclusivo; default 50, máximo 100, parámetros repetidos/desconocidos o mal codificados dan 400. Respuesta
P2AuditPage: items con position decimal, receivedAtUtc y event; nextCursor nullable. Orden de
ingreso; cursor no concede acceso y no representa snapshot. No-store en ambos proveedores.
El acceso al historial se registra en audit.reads antes de revelar datos. Ver SPEC-25.

Web consume esta operación desde `/admin/audit`, sin cambios en el contrato: solicita páginas
de 50 registros, conserva from/to entre cursores y reinicia el cursor al cambiar los filtros.
Las fechas introducidas en hora local se convierten a UTC. La UI solo lee; la sesión ADMIN
se valida de nuevo en Core en cada consulta. `producer` admite core, vod y waf; los bloqueos del WAF
llegan sin actor ([ADR-032](adr/ADR-032-evidencia-waf-auditor.md)).

En el despliegue completo, Core y Auditor comparten `audit-query`; Auditor no pertenece a la
red general de APIs ni a la mensajería de los dominios. Su conexión al mismo broker usa
`audit-messaging` y su PostgreSQL, `audit-data`. Esta frontera de red complementa los
permisos anteriores sin cambiar rutas, schemas, credenciales ni códigos de respuesta;
ver [ADR-030](adr/ADR-030-segmentacion-red.md).

## URL de ingesta en el perfil C5

`GET /api/channels/{channelId}/streams` devuelve en `rtmpUrl` la URL estable del
balanceador RTMPS. El propietario puede conservar esa dirección en OBS entre emisiones.
La asignación se realiza al conectar y autorizar la publicación.

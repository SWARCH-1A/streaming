# Mapa de responsabilidades y especificaciones — P2

Una responsabilidad funcional no equivale a un proceso. Core agrupa módulos con transacciones
locales; Gateway, Streaming, Chat, VOD y Notificaciones tienen sus fronteras descritas en
[ADR-015](adr/ADR-015-arquitectura-p2.md).

| Responsable funcional | Propiedad | SPEC y requisitos | Ubicación actual |
| --- | --- | --- | --- |
| Core / Cuentas | Identidad, sesiones, perfil, recuperación, cifrado y outbox de entrega; rol administrativo | [SPEC-01 P2](spec-p2/spec_01_auth.md); RF-001…007 y RF-076/079 | services/core, módulo accounts; Web en apps/web/src/modules/accounts |
| Core / Canales y seguimiento | Canal, propiedad, follow/unfollow | [SPEC-03 P2](spec-p2/spec_03_channel.md); RF-008…016; RF-077 | services/core, módulo channels |
| Core / Catálogo | Categorías, etiquetas, valores activos, tombstones y caché de la lectura pública en P4 | SPEC-06; RF-066…069; ADR-034 | services/core, módulo taxonomy; Redis privado descartable |
| Core / Discovery | Proyección pública y consultas live/canal | [SPEC-07 P2](spec-p2/spec_07_disc.md); RF-070…073 | services/core, módulo discovery |
| Streaming / Media | Fuente, cupo, reloj, generaciones, leases, rendiciones Enhanced RTMPS recibidas, HLS/captura por rendición (ADR-026); publicación de referencias durables de segmentos; cercado por versión Cuentas, inbox y reconciliación de suspensión. URL RTMPS estable, afinidad por generación y cupo por origen en el perfil [C5](adr/ADR-037-origenes-mediamtx.md) | [SPEC-04 P2](spec-p2/spec_04_stream.md); RF-017…030 | services/streaming; infra/media |
| Chat | Mensajes, cuota, orden, dedupe, moderación y replay durable | [SPEC-05 P2](spec-p2/spec_05_chat.md); RF-031…037, RF-082…083 | services/chat |
| VOD | Biblioteca, metadatos, vínculo a sesión, borradores, publicación, objetos y búsqueda VOD | [SPEC-14](spec-p2/spec_14_vod.md); RF-013, RF-056…062, RF-074…075, RF-080…081 | services/vod: Go, PostgreSQL privado, MinIO/S3; Web src/modules/vod; ADR-022 |
| Notificaciones | Bandeja, lectura, preferencias, dispositivos, entrega SMTP e intentos por medio | [SPEC-20](spec-p2/spec_20_notifications.md); RF-004, RF-052…055 | `services/notifications`: Node.js 24/TypeScript, PostgreSQL y SMTP (ADR-020); Cuentas proporciona evento y claim/result (ADR-017) |
| Watch parties | Visualización conjunta y permisos de sala | [SPEC-21](spec-p2/spec_21_watch_party.md); RF-046…051; políticas P2-01…03 cerradas en [ADR-025](adr/ADR-025-watch-parties-en-core.md) | Core (`watchparty`), con composición de reproductores en Web |
| Subtítulos / accesibilidad | WebVTT de propietario para VOD; publicación/sincronía y controles accesibles | [SPEC-22](spec-p2/spec_22_subtitles.md); RF-063…065; P2-04…05 | services/vod e interfaz Web src/modules/vod; perfil contracts/webvtt.py; aceptación audiovisual Web/Android ejecutada, revisión humana e iOS pendientes |
| Web | SSR, rutas, HTML inicial, hidratación y módulos de interacción. La integración opera la reserva fría. En P4 el servidor SSR descubre los Gateways saludables | [SPEC-18](spec-p2/spec_18_ssr.md); RNF-002/035…037; ADR-036 | apps/web (`src/server`), [laboratorio B3](../labs/p4-b3/README.md) y [laboratorio B4](../labs/p4-b4/README.md) |
| Móvil | Experiencia de espectador KMP + Compose, sesión segura y push | [SPEC-19](spec-p2/spec_19_mobile.md); RNF-002/007 | apps/mobile: shared, androidApp e iosApp; ADR-021; agregados canal/live/VOD, follow, bandeja/preferencias y replay/subtítulos; push pendiente |
| Gateway / integración | Entrada, agregación por pantalla, errores parciales, HTTP/WS/HLS, broker compartido y registro de Gateways en P4 | [SPEC-16](spec-p2/spec_16_gateway.md), [SPEC-17](spec-p2/spec_17_broker.md), [SPEC-10](spec-p2/spec_10_contracts.md) y [SPEC-24](spec-p2/spec_24_deployment.md); RNF-003/006/023/051 | services/gateway (Go) y Caddy ([ADR-033](adr/ADR-033-balanceo-gateway.md)); Consul en infra/discovery ([ADR-036](adr/ADR-036-descubrimiento-gateway-consul.md)); contracts, infra/broker (ADR-016) y tests compartidos |
| Administración | Operaciones privilegiadas sobre cada dominio y UI común | [SPEC-23](spec-p2/spec_23_admin.md); RF-076…079; P2-17 | Core accounts/administration y Web modules/administration: rol, listados, estado y outbox; retirada VOD/replay, suspensión live e imágenes verificadas; WS combinado y revisión humana pendientes |
| Auditoría P3 / Persona 4 | Evidencia de seguridad durable y consulta protegida; productores Core/VOD y bloqueos del WAF (ADR-032); consola Web de investigación | [SPEC-25](spec-p3/spec_25_security_audit.md); RNF-022/024/025/027/028/032 | services/audit; infra/audit; adaptadores Core/VOD; Web modules/administration, ruta /admin/audit; ADR-028 |
| Segmentación P3 / despliegue | Redes por propiedad de datos, API, mensajería y dependencias auxiliares; vistas de despliegue | [SPEC-24](spec-p2/spec_24_deployment.md), [escenario P3](p3/segmentacion-red.md); RNF-025/027/028/032 | compose.yaml, infra/broker, infra/audit; infra/local/network_policy.py; ADR-030 |

La bandeja VOD por canal puede componerse en Gateway, pero VOD conserva su consulta y autorización.
Core no almacena metadatos de biblioteca ni lee su base. Notificaciones no se convierte en autoridad
de follow. Chat no delega moderación en VOD. Cada dueño documenta datos, permisos y fallos.

## Base de implementación

Las [SPEC P1](spec-p1/README.md) conservan contratos de las capacidades existentes. P2 mantiene
sus invariantes de registro transaccional, identidad opaca, propiedad y aislamiento de bases.
La retención efímera de Chat, SPA y eventos HTTPS punto a punto son perfiles P1; para P2 rigen
las SPEC actuales, SSR y broker con consumidores independientes.

Integración mantiene infra/local/dev.py, infra/p1/manage.py y el
[perfil AWS de P4](../infra/cloud/README.md) (Terraform, redes, certificados, imágenes
y encendido/parada; ADR-039). El [arnés de rendimiento cloud](../labs/p4-cloud/README.md)
genera tráfico desde AWS y conserva la propiedad de datos de los servicios.
El arranque local incluye RabbitMQ
por defecto junto con VOD, PostgreSQL privado, MinIO, buffer Media y agregación Gateway. Cuentas publica la solicitud de recuperación y
ofrece claim/result privados; Notificaciones incorpora el consumidor, PostgreSQL y SMTP con
Mailpit local según ADR-020. Los fixtures P1
conservan HTTP y sus almacenes separados.

No se asignan integrantes nominales desde este mapa. Cada responsable cierra sus
[decisiones pendientes](decisiones_pendientes_p2.md), selecciona tecnología mediante ADR y
ratifica las interfaces marcadas en revisión y completa schemas bloqueados antes de integrar sus consumidores. Los módulos Core siguen en su
proceso; no cuentan por separado para los seis componentes de lógica.

Integración mantiene dieciocho suscripciones con efecto, incluidas las dos de auditoría P3
(ADR-028), y el retiro auditable de las dos colas
iniciales sin consumidor conforme a [ADR-027](adr/ADR-027-suscripciones-con-efecto-y-retiro-auditable.md).

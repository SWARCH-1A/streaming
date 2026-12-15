## Equipo

**Nombre:** 1A

#### Integrantes

- Juan David Ardila Pacheco

- Juan David Cardenas Galvis

- Laura Vanesa Alvarez Lafont

- Nelson Ivan Castellanos Betancourt

- David Sebastian Hurtado Sanchez

- Daniel Rodriguez

## Software System

**Nombre:** Vault tv

**Logo:**

![Logo de Vault tv](assets/p4/vault-tv-logo.png)

### Dominio y objetivo

El dominio es la transmisión audiovisual en vivo. En el prototipo 1 construimos lo básico: un streamer configura su canal y transmite, y los demás usuarios encuentran la transmisión, la reproducen y conversan en el chat.

Para el prototipo 2 el objetivo es que la plataforma funcione más allá del momento en vivo. Las transmisiones quedan grabadas, los usuarios siguen canales y reciben avisos, el streamer modera su chat y un administrador puede suspender cuentas o retirar contenido. Además de la web, ahora hay una aplicación móvil para Android.

### Funcionalidades

- Cuentas: registro, inicio y cierre de sesión, edición de perfil y avatar, y recuperación de contraseña por correo.

- Configuración y emisión: el propietario de un canal configura título, categoría y hasta cinco etiquetas. Desde OBS u otro cliente compatible con RTMPS inicia la transmisión, que se publica cuando se verifica que se puede reproducir. Si el emisor envía varias calidades, el espectador puede elegir entre ellas.

- Descubrimiento: listado de transmisiones en vivo ordenado por espectadores, búsqueda de canales y títulos, filtros por categoría y etiqueta, y sección de grabaciones.

- Chat y moderación: chat en tiempo real durante la transmisión. El streamer puede borrar mensajes, borrar todos los mensajes de un usuario y bloquearlo de forma temporal o permanente.

- Grabaciones (VOD): cada transmisión se graba automáticamente. Según la preferencia del canal se publica sola al terminar o queda pendiente para que el propietario la edite, la publique o la borre. Al verla se reproduce también el chat en el mismo orden en que se escribió (chat replay).

- Subtítulos: el propietario puede subir pistas WebVTT a sus grabaciones.

- Seguimiento y notificaciones: los usuarios siguen canales y reciben un aviso cuando un canal seguido sale en vivo. Los avisos llegan a una bandeja dentro de la plataforma y, si el usuario lo activa, también por correo.

- Watch parties: salas privadas, con código de acceso, donde se ven hasta cuatro transmisiones al mismo tiempo.

- Administración: un administrador lista usuarios y canales, suspende o reactiva cuentas y retira contenido. Una cuenta suspendida pierde sus sesiones, su transmisión se detiene y sus grabaciones dejan de estar disponibles.

- Aplicación móvil: cliente Android para espectadores con inicio de sesión, descubrimiento, reproducción en vivo y VOD, chat, seguimiento y bandeja de avisos.

### Límites de alcance

En este prototipo no incluimos pagos, suscripciones de pago ni contenido premium. La aplicación móvil no permite transmitir desde la cámara del teléfono. Los subtítulos se cargan como archivos WebVTT. No hay transcripción automática ni subtítulos en vivo. Las watch parties no sincronizan la reproducción entre dispositivos. El envío de notificaciones push al teléfono quedó pendiente. Los avisos funcionan por bandeja y correo.

## Estructuras Arquitectónicas

### Vista de componentes y conectores

![Vista de componentes y conectores](assets/p4/Vault-TV-P4-CyC.jpeg)

#### Elementos arquitectónicos

| **Componente** | **Tipo** | **Tecnología** | **Responsabilidad** |
| --- | --- | --- | --- |
| web-fe (SSR) | Presentación | TypeScript + React Router (Node.js) | Arma las páginas en el servidor con los datos iniciales y las entrega como HTML. Consulta a Consul qué Gateways están sanos. |
| web-spare (SSR) | Presentación (reserva fría) | TypeScript + React Router (Node.js) | Copia de web-fe que permanece apagada y se activa si la principal falla. |
| mobile-fe | Presentación | Kotlin Multiplatform + Compose | Aplicación Android para espectadores: sesión, descubrimiento, en vivo, VOD, chat, seguimiento y bandeja de avisos. |
| waf | Seguridad (entrada) | nginx + ModSecurity v3 + OWASP CRS 4.25 | Única entrada pública por HTTPS, con un puerto para web (3445) y otro para móvil (3446). Bloquea con 403 los ataques y reenvía cifrado lo permitido al reverse proxy de cada entrada. |
| reverse-proxy web | Comunicación / balanceo | Caddy | Entrada de la web. Reparte las peticiones entre los dos API Gateway (round robin) y deja de enviar a uno que no responda. Envía HSTS y elimina cabeceras de identidad que mande un cliente. |
| reverse-proxy móvil | Comunicación / balanceo | Caddy | Cumple lo mismo para la aplicación móvil. Al ser independiente, una falla en una entrada no afecta a la otra. |
| api-gateway (2 réplicas) | Comunicación | Go | api-gateway-1 y api-gateway-2. Dirigen cada ruta a su servicio, arman en una sola respuesta los datos de cada pantalla y devuelven lo disponible si una parte falla. Cortan temporalmente la lectura de VOD en Explorar cuando falla (Circuit Breaker). |
| Consul | Descubrimiento | HashiCorp Consul | Guarda la lista de Gateways y comprueba su salud. |
| Registrador de servicios | Descubrimiento | Script shell | Registra y retira los Gateways en Consul. |
| core-ms | Lógica | Java (Spring Boot) | Cuentas, perfiles, canales, categorías, etiquetas, búsqueda de transmisiones, sesiones y permisos. Crea cuenta, perfil y canal en una sola transacción. |
| chat-ms | Lógica | Go | Salas de chat en vivo. Recibe, autoriza, deduplica, limita, ordena, guarda y reparte los mensajes en tiempo real. |
| streaming-ms | Lógica | Rust | Configuración y claves de transmisión, ciclo de las sesiones en vivo y proyección pública. Incluye el adaptador de medios e informa la salud de cada origen MediaMTX. |
| balanceador de medios | Comunicación / balanceo | HAProxy (TCP) | Recibe las publicaciones RTMPS y las reparte entre los dos orígenes MediaMTX según cuál tenga menos conexiones. |
| media-router | Control | Python | Cada 2 segundos consulta a streaming-ms la salud de los orígenes y habilita o drena cada uno en el balanceador de medios. |
| media-server y media-origin-1 | Lógica | MediaMTX | Dos orígenes que reciben datos por RTMPS y los entregan como HLS. Comparten máquina y volumen de captura. |
| media-recorder | Lógica | Go (con FFmpeg) | Toma las grabaciones de las emisiones de un buffer durable en disco, las entrega a VOD y publica eventos al broker. |
| vod-ms | Lógica | Go | Biblioteca de grabaciones: metadatos, publicación, manifiestos, subtítulos WebVTT y acceso a los archivos de video. |
| notifications-ms | Lógica | TypeScript (Node.js) | Bandeja, marcado de leído, preferencias y entregas. Decide destinatarios a partir de los eventos y envía correos, incluido el de recuperación de contraseña. |
| audit-ms (Security Logger y Auditor) | Lógica | Go | Recibe los eventos de seguridad de Core, VOD y el WAF, los guarda sin duplicados y se los entrega a Core para /admin/audit. |
| waf-relay | Comunicación | Go | Lee los bloqueos que registra el WAF y los publica en el broker. |
| balanceador de brokers | Comunicación / balanceo | HAProxy (TCP) | Punto de conexión único de los servicios hacia el cluster de RabbitMQ. |
| broker-1, broker-2, broker-3 | Comunicación | RabbitMQ (cluster) | Tres nodos que funcionan como uno, con colas de cuórum. Reparten de forma durable eventos y trabajos, con una cola por consumidor. No contienen reglas de negocio. |
| core-db | Datos | PostgreSQL | Cuentas, sesiones, perfiles, canales, catálogo y proyección de transmisiones. Solo core-ms lo lee y escribe. |
| catalog-cache | Datos (caché) | Redis | Copia temporal del catálogo de categorías y etiquetas (Cache-Aside). Se activa por configuración. |
| object-db | Datos | Archivos locales | Avatares de perfil y portadas de canal, en el disco de core-ms. Solo core-ms los lee y escribe. |
| chat-db | Datos | Redis | Estado temporal del chat: mensajes recientes, secuencias y cuotas. Solo chat-ms lo usa. |
| chat-pg | Datos | PostgreSQL | Mensajes durables del chat e historial. Solo chat-ms lo lee y escribe. |
| live-db | Datos | PostgreSQL | Configuración y estado de las sesiones en vivo y outbox de eventos. |
| vod-db | Datos | PostgreSQL | Metadatos de las grabaciones y estado de publicación. Solo vod-ms lo lee y escribe. |
| vod-object-db | Datos | MinIO (S3) | Segmentos de video, manifiestos y subtítulos. vod-ms escribe y media-recorder lee. |
| notifications-db | Datos | PostgreSQL | Avisos, preferencias, dispositivos e intentos de entrega. |
| audit-db | Datos | PostgreSQL | Traza de eventos de seguridad. Auditoría escribe con un usuario y lee con otro, y ninguno puede editar ni borrar. |

#### Conectores

| **Origen** | **Destino** | **Conector** | **Propósito** |
| --- | --- | --- | --- |
| web-client | waf | HTTPS / WSS | Todas las peticiones del navegador entran por el WAF (puerto 3445). |
| mobile-fe | waf | HTTPS / WSS | La aplicación Android entra por el WAF (puerto 3446). |
| waf | reverse-proxy web | HTTPS / WSS | Reenvía las peticiones web permitidas y verifica el certificado de Caddy. |
| waf | reverse-proxy móvil | HTTPS / WSS | Reenvía las peticiones móviles permitidas y verifica el certificado de Caddy. |
| reverse-proxy web | api-gateway-1, api-gateway-2 | HTTPS / WSS | Reparte las peticiones web por round robin, con revisión de salud. |
| reverse-proxy móvil | api-gateway-1, api-gateway-2 | HTTPS / WSS | Reparte las peticiones móviles por round robin, con revisión de salud. |
| api-gateway | web-fe | HTTPS | Entrega las páginas renderizadas en el servidor. |
| api-gateway | web-spare | HTTPS | Envía las páginas a la reserva cuando se activa. |
| web-fe | api-gateway | REST (HTTPS) | Obtiene los datos agregados de cada pantalla y las operaciones. |
| web-fe | Consul | HTTPS | Consulta qué Gateways están sanos. |
| Registrador de servicios | Consul | HTTPS | Registra y retira los Gateways. |
| Consul | api-gateway | HTTPS | Comprueba la salud de cada réplica. |
| api-gateway | core-ms | REST (HTTPS) | Registro, sesión, perfil, canales y catálogo. |
| api-gateway | core-ms | GraphQL (HTTPS) | Búsqueda y listado de transmisiones y canales con los campos y filtros que pide el cliente. |
| api-gateway | chat-ms | REST (HTTPS) | Historial reciente de la sala. |
| api-gateway | chat-ms | WebSocket (WSS) | Canal persistente para enviar y recibir mensajes. |
| api-gateway | streaming-ms | REST (HTTPS) | Configuración y estado de las transmisiones. |
| api-gateway | streaming-ms | HLS (HTTPS) | Contenido audiovisual para reproducción. |
| api-gateway | vod-ms | REST (HTTPS) | Grabaciones, publicación y retirada. La lectura de Explorar está protegida con Circuit Breaker. |
| api-gateway | notifications-ms | REST (HTTPS) | Bandeja, marcado de leído y preferencias. |
| broadcast-client (OBS) | balanceador de medios | RTMPS | Audio y video desde el streamer. |
| balanceador de medios | media-server, media-origin-1 | RTMPS (TCP) | Asigna cada emisión al origen con menos conexiones (leastconn). |
| media-router | streaming-ms | REST (HTTPS) | Consulta la salud y disponibilidad de cada origen. |
| media-router | balanceador de medios | Socket de administración (local) | Habilita o drena cada origen. |
| media-server | streaming-ms | REST (HTTPS) | Autorización de la emisión. |
| streaming-ms | media-server | REST / HLS (HTTPS) | Control de las emisiones y lectura de manifiestos y segmentos. |
| media-server | media-recorder | Volumen compartido | Entrega la captura nativa de cada emisión. |
| media-recorder | streaming-ms | REST (HTTPS) | Consulta el estado de las sesiones. |
| vod-ms | media-recorder | REST (HTTPS) | Solicita las grabaciones capturadas. |
| chat-ms, streaming-ms, vod-ms, notifications-ms | core-ms | REST (HTTPS) | API interna de Core para validar identidad y permisos. |
| core-ms | streaming-ms | REST (HTTPS) | Consulta el contexto y el estado de las transmisiones para Discovery y Watch party. |
| streaming-ms | chat-ms | REST (HTTPS) | Avisa los cambios de la sesión en vivo a la sala de chat. |
| chat-ms | vod-ms | REST (HTTPS) | Consulta el contexto de la grabación para el replay del chat. |
| core-ms | audit-ms | REST (HTTPS) | Consulta de eventos para /admin/audit, tras verificar que el usuario es ADMIN. |
| streaming-ms | balanceador de brokers | AMQPS | Publica eventos del ciclo de vida de las sesiones. |
| balanceador de brokers | core-ms | AMQPS | Core consume eventos para actualizar Discovery. |
| balanceador de brokers | chat-ms | AMQPS | Chat consume eventos para abrir y cerrar salas. |
| balanceador de brokers | vod-ms | AMQPS | VOD consume eventos para preparar la grabación. |
| balanceador de brokers | notifications-ms | AMQPS | Notificaciones consume eventos para avisar a los seguidores. |
| balanceador de brokers | audit-ms | AMQPS | Auditoría consume los eventos de seguridad. |
| media-recorder | balanceador de brokers | AMQPS | Publica eventos de la captura. |
| core-ms, vod-ms | balanceador de brokers | AMQPS | Publican eventos de seguridad, como accesos denegados. |
| waf-relay | balanceador de brokers | AMQPS | Publica los bloqueos del WAF. |
| balanceador de brokers | broker-1, broker-2, broker-3 | AMQPS (TCP) | Reparte las conexiones entre los nodos disponibles. |
| broker-1, broker-2, broker-3 | entre sí | Protocolo de cluster con TLS mutuo | Replican las colas de cuórum. |
| waf | waf-relay | Volumen compartido | El WAF escribe un archivo por cada bloqueo y el relay los lee. |
| core-ms | core-db | DB Connector | Cuentas, sesiones, perfiles, catálogo y proyección de transmisiones. |
| core-ms | catalog-cache | DB Connector (TLS) | Lee y llena la caché del catálogo. |
| core-ms | object-db | Sistema de archivos | Guardado y lectura de avatares y portadas. |
| chat-ms | chat-db | DB Connector | Mensajes recientes, secuencias y cuotas. |
| chat-ms | chat-pg | DB Connector | Guardado durable y lectura del historial. |
| streaming-ms | live-db | DB Connector | Configuración y ciclo de vida de las transmisiones. |
| vod-ms | vod-db | DB Connector | Metadatos y estado de publicación. |
| vod-ms | vod-object-db | S3 (HTTPS) | Escritura de segmentos, manifiestos y subtítulos. |
| media-recorder | vod-object-db | S3 (HTTPS) | Lectura de los objetos de las grabaciones. |
| notifications-ms | notifications-db | DB Connector | Avisos, preferencias, dispositivos e intentos de entrega. |
| audit-ms | audit-db | DB Connector (TLS) | Guarda y consulta los eventos de seguridad. |

#### Estilos de Arquitectura utilizado:

La arquitectura sigue siendo mixta. Mantenemos los estilos del prototipo 3 y agregamos patrones de disponibilidad, rendimiento y escalabilidad.

**Cliente - servidor:** el navegador y la aplicación móvil piden datos y operaciones a los servicios a través del reverse proxy. OBS publica audio y video directamente al media-server por RTMPS.

**Separación por capas lógicas:** la presentación está en web-fe y en la aplicación móvil. La entrada, en el reverse proxy y el API Gateway. Las reglas de negocio, en Core, Streaming, Chat, VOD y Notificaciones y la persistencia, en las bases de cada servicio.

**Arquitectura distribuida por servicios:** Core, Streaming, Chat, VOD y Notificaciones corren como procesos independientes, cada uno con su propia base de datos, y se comunican mediante contratos explícitos.

**API Gateway:** en lugar de que el cliente haga varias llamadas para armar una pantalla, el gateway las hace por él y devuelve todo junto. Así web y móvil reciben lo mismo, y si un servicio secundario falla la pantalla se sigue mostrando con lo demás.

**Publicador - suscriptor (eventos)**: lo que no necesita respuesta inmediata va por RabbitMQ. Por ejemplo, cuando Streaming publica que un canal salió en vivo, Core actualiza Discovery, Chat abre la sala, VOD prepara la grabación y Notificaciones avisa a los seguidores, cada uno desde su propia cola y sin que Streaming tenga que esperarlos.

**Monolito Core con subarquitectura modular:** Cuentas, Canales, Catálogo, Discovery, Administración y Watch party tienen responsabilidades separadas, pero comparten proceso y base de datos. Esto permite transacciones conjuntas cuando hace falta, como al registrar cuenta, perfil y canal.

### Vista de despliegue

![Vista de despliegue](assets/p4/vista-despliegue.png)

En la vista de despliegue P4, Vault TV ocupa ocho instancias AWS EC2 m7i-flex.large en us-east-2a, con 2 vCPU, 8 GiB de RAM y Ubuntu 24.04 por máquina. Terraform aprovisiona las instancias y deploy.py ejecuta Docker Compose en el anfitrión asignado a cada servicio. vault-edge coordina Docker Swarm, que extiende las redes overlay a través de la VPC. Las IP elásticas de vault-edge y vault-media mantienen estables las entradas de cliente.

El dibujo de Excalidraw detalla siete nodos de aplicación y señala ocho destinos SSH. La topología de Terraform confirma que la octava instancia, vault-load-http, se dedica a generar tráfico de prueba con k6 y herramientas de publicación y reproducción.

El navegador entra por HTTPS o WSS en el puerto 3445 de vault-edge, publicado hacia waf:8443. La app móvil usa HTTPS o WSS en el puerto 3446 del mismo nodo, publicado hacia waf:8444. La publicación de video usa RTMPS en el puerto 11938 de vault-media, redirigido a media-ingress:1936. La interfaz de Mailpit se publica en 127.0.0.1:8025 de vault-edge y apunta a mailpit:8025.

| **Elemento de software** | **Tecnología del entorno de ejecución** | **Puertos internos** |
| --- | --- | --- |
| waf (vault-edge) | Nginx, ModSecurity y OWASP CRS 4.25 | 8443, 8444 |
| reverse-proxy-web (vault-edge) | Caddy 2 | 3443 |
| reverse-proxy-mobile (vault-edge) | Caddy 2 | 3443 |
| waf-audit (vault-edge) | Volumen Docker de logs de ModSecurity | — |
| consul (vault-edge) | Consul 2.1 | 8501 |
| discovery-provision (vault-edge) | Shell (sh), tarea efímera | — |
| discovery-registrar (vault-edge) | Shell (sh) y Consul 2.1 | — |
| waf-relay (vault-edge) | Go 1.26 | — |
| mailpit (vault-edge) | Mailpit 1.27 | 1025, 8025 |
| api-gateway-1 (vault-app-a) | Go 1.26 | 8097 |
| web-fe (vault-app-a) | Node.js 24, renderizado en servidor (SSR) | 3443 |
| notifications (vault-app-a) | Node.js 24 y TypeScript | 8095 |
| notifications-db (vault-app-a) | PostgreSQL 18 | 5432 |
| broker-1 (vault-app-a) | RabbitMQ 4.3 y Erlang/OTP | 5671, 15671, 25672 |
| api-gateway-2 (vault-app-b) | Go 1.26 | 8097 |
| web-spare (vault-app-b) | Node.js 24, reserva fría de Web SSR | 3443 |
| auditoria (vault-app-b) | Go 1.26, Logger y Auditor | 8096 |
| audit-db (vault-app-b) | PostgreSQL 18 | 5432 |
| broker-2 (vault-app-b) | RabbitMQ 4.3 y Erlang/OTP | 5671, 15671, 25672 |
| core-ms (vault-core) | Java 25 (JRE) y Spring Boot 4.1 | 8081, 8082 |
| core-db (vault-core) | PostgreSQL 18 | 5432 |
| object-db (vault-core) | Volumen Docker de archivos de Core | — |
| catalog-cache (vault-core) | Redis 8 | 6379 |
| broker-lb (vault-core) | HAProxy 3.2 | 5671, 15671 |
| media-ingress (vault-media) | HAProxy 3.2, balanceo RTMPS | 1936 |
| media-router (vault-media) | Python 3.12, controlador de HAProxy | — |
| media-server (vault-media) | MediaMTX 1.21, origen 0 | 1936, 8888, 9997 |
| media-origin-1 (vault-media) | MediaMTX 1.21, origen 1 | 1936, 8888, 9997 |
| streaming-ms (vault-media) | Rust 1.98, Tokio y adaptador Media | 8080, 8090, 8091, 8888 |
| live-db (vault-media) | PostgreSQL 18.6 | 5432 |
| media-recorder (vault-media) | Go 1.26 y FFmpeg | 8890 |
| chat-ms (vault-chat) | Go 1.26 | 8085, 8086 |
| chat-db (vault-chat) | Redis 8 | 6379 |
| chat-pg (vault-chat) | PostgreSQL 18 | 5432 |
| broker-3 (vault-chat) | RabbitMQ 4.3 y Erlang/OTP | 5671, 15671, 25672 |
| vod-ms (vault-vod) | Go 1.26 | 8098, 8099 |
| vod-db (vault-vod) | PostgreSQL 18.6 | 5432 |
| vod-object-db (vault-vod) | MinIO con API compatible con S3 | 9000 |
| minio-init (vault-vod) | MinIO Client, tarea efímera | — |
| Pruebas de carga (vault-load-http) | k6, publicadores y reproductores de ensayo | — |
| Navegador web | Motor JavaScript del navegador | — |
| mobile-fe | Kotlin Multiplatform en Android (ART) e iOS | — |
| Publicador de video | OBS o cliente RTMPS equivalente | — |
| PC del operador | Terraform y Python 3 (deploy.py, power.py) | — |

#### Relaciones

- Deployed-in (líneas punteadas). Las flechas naranjas discontinuas asignan cada instancia a su contenedor, volumen o entorno de dispositivo. Los marcadores en los recuadros punteados indican que el mismo componente también pertenece a esas redes.

- Comunicación del navegador y Android/iOS. mobile-fe usa HTTPS o WSS por vault-edge:3446, publicado hacia waf:8444. El navegador entra por vault-edge:3445 hacia waf:8443. El WAF reenvía a su proxy Caddy en el puerto interno 3443. Ambos proxies llegan a los Gateways por gateway-ingress. Las páginas web pasan a Web SSR por presentation y el Gateway enruta las solicitudes de API, WebSocket y HLS a sus servicios.

- Descubrimiento. discovery-provision prepara Consul y discovery-registrar inscribe ambas instancias del Gateway. Consul comprueba su salud por HTTPS y Web SSR consulta el registro desde la red discovery.

- Ingesta, HLS y grabaciones. media-router controla qué orígenes MediaMTX reciben conexiones RTMPS nuevas. El adaptador de Streaming sirve HLS desde el origen de la sesión. media-recorder escribe las grabaciones en MinIO y VOD las lee por vod-storage.

- Mensajería, auditoría y correo. Los servicios acceden al clúster por AMQPS a través de broker-lb. waf-relay lee el volumen waf-audit y publica eventos para Auditoría, que los guarda en audit-db. Core consulta Auditoría por audit-query y Notificaciones entrega correo de prueba a Mailpit por smtp.

- Redes de datos. Las bases PostgreSQL se conectan a sus servicios mediante redes dedicadas. Core llega a su Redis por catalog-cache-data y Chat a su Redis por chat-cache.

- Red privada y operación. Cada nombre de red overlay identifica una sola red entre máquinas. Swarm usa 2377/TCP, 7946/TCP y UDP, y 4789/UDP dentro de la VPC. El PC del operador accede por SSH (22/TCP) a las ocho instancias desde los rangos administrativos autorizados.

#### Descripción de patrones arquitectónicos utilizados

- Despliegue orientado a contenedores. Cada servicio se empaqueta con su propio entorno de ejecución. La asignación por anfitrión permite mantener distintas tecnologías en el mismo nodo y extender la segmentación con Swarm.

- Despliegue distribuido con clientes remotos. Las siete instancias de aplicación se comunican por las redes overlay de Swarm. Los clientes remotos usan las entradas de vault-edge para web y móvil y de vault-media para la ingesta. La instancia vault-load-http ejecuta el generador de pruebas con recursos de cómputo propios.

- Borde por tipo de cliente. Los dos Caddy aplican rutas específicas para navegador y móvil. El WAF inspecciona ambos recorridos y concentra su registro de auditoría.

- Balanceo y descubrimiento. Caddy distribuye solicitudes en turno rotatorio entre dos Gateways saludables en hosts distintos. En medios, HAProxy selecciona el origen con menos conexiones. Ambos orígenes comparten el dominio de fallo de vault-media.

- Mensajería asíncrona en clúster. Los tres miembros RabbitMQ se ejecutan en vault-app-a, vault-app-b y vault-chat. Las colas de cuórum mantienen réplicas entre los miembros.

- Reserva fría de Web SSR. web-spare permanece detenido en vault-app-b durante la operación normal. El controlador verifica su disponibilidad antes de dirigirle las solicitudes de página.

- Caché bajo demanda (cache-aside). Core reutiliza las lecturas de Catálogo en catalog-cache y consulta PostgreSQL cuando la instantánea no está disponible en Redis.

### Vista en capas

![Vista en capas](assets/p4/Vault-TV-P4-Layered.png)

Organizamos Vault TV en **seis capas lógicas**, numeradas desde **Datos (capa 1)** hasta **Presentación (capa 6)**. En P4 incorporamos una capa de Plataforma compartida para los medios y ampliamos Orquestación con el descubrimiento de Gateways. También distinguimos las entradas Web y Móvil y mostramos la reserva fría de Web SSR. La figura agrupa los componentes por la función que cumplen. C&C muestra sus conexiones en ejecución y Despliegue ubica las instancias, redes y volúmenes.

| **Capa** | **Elementos** | **Función** |
| --- | --- | --- |
| 6. Presentación | mobile-fe, web-fe (SSR) y web-spare (SSR) | La app móvil renderiza la interfaz en el dispositivo y coordina la navegación y las llamadas a la API. Web SSR genera HTML en el servidor, incluida la consola de auditoría. web-spare cumple el mismo papel que el SSR principal y permanece detenido hasta que el perfil B3 necesita activarlo. |
| 5. Entrada y seguridad | WAF, Reverse Proxy Web, Reverse Proxy Móvil y waf-relay | El WAF compartido inspecciona las solicitudes de Web y Móvil con ModSecurity y OWASP CRS. Cada Caddy aplica las rutas de su entrada y reparte las solicitudes admitidas entre los Gateways sanos. waf-relay lee el registro del WAF y publica los eventos de seguridad. |
| 4. Orquestación | API Gateway, Consul, Registrador de servicios y Broker | El Gateway reenvía las solicitudes a Web SSR o al servicio de dominio correspondiente y compone agregados como Explorar. Su cliente de VOD incorpora el Circuit Breaker de Explorar. Consul registra la salud de las instancias de Gateway y el Registrador aplica sus altas y bajas. Broker ofrece mensajería asíncrona a los productores y consumidores. |
| 3. Lógica | core-ms, chat-ms, streaming-ms, vod-ms, notifications-ms, audit-ms y media-recorder | Core gestiona cuentas, canales, Catálogo, Discovery y Watch Party. Chat mantiene las salas, el historial y el replay. Streaming controla las sesiones y la publicación en vivo. VOD administra las grabaciones. Notificaciones gestiona la bandeja, las preferencias y los envíos. Auditoría registra y consulta evidencia con el Security Logger y el Auditor. Media Recorder captura segmentos y coordina su entrega a VOD. |
| 2. Plataforma compartida | media-router, Balanceador de medios y Orígenes MediaMTX | MediaMTX recibe las publicaciones RTMPS y sirve los medios en HLS. En el perfil opcional C5, HAProxy reparte las nuevas conexiones entre los orígenes disponibles y media-router habilita o drena orígenes según la capacidad. El perfil local habitual usa un solo origen. |
| 1. Datos | object-db, core-db, catalog-cache, chat-db, chat-pg, live-db, vod-db, vod-object-db, notifications-db, audit-db y media-native-recordings | Reúne los almacenes de los servicios, las copias temporales de Redis y el volumen de captura que comparten MediaMTX y Media Recorder. |

Web SSR y la app móvil están en Presentación porque ambos se encargan de la interfaz. La diferencia está en dónde se genera. La app renderiza en el dispositivo, mientras que Web SSR devuelve HTML desde el servidor. Media Recorder queda en Lógica porque organiza la captura, conserva el avance y entrega los archivos a VOD. MediaMTX queda en Plataforma compartida porque proporciona la ingesta, la captura nativa y el acceso a los medios. Esta separación permite ampliar el número de orígenes sin cambiar quién autoriza una emisión o quién publica una grabación.

#### Relaciones entre capas

Las cinco flechas de la figura usan «allowed-to-use». La punta señala la capa cuya capacidad se utiliza. Cada flecha resume una dependencia entre bandas. Las relaciones concretas entre componentes se detallan en las tablas siguientes.

| **Relación dibujada** | **Propósito** |
| --- | --- |
| Presentación → Entrada y seguridad | La app móvil accede a Vault TV por la entrada móvil del WAF y su Reverse Proxy. |
| Entrada y seguridad → Orquestación | Los dos Caddy envían solicitudes al API Gateway. waf-relay usa Broker, ubicado en la banda de Orquestación, para publicar eventos de seguridad. |
| Orquestación → Lógica | El Gateway llama a los servicios de dominio para reenviar una operación o reunir los datos de una pantalla. |
| Lógica → Plataforma compartida | Streaming usa las capacidades de control y reproducción de los orígenes MediaMTX. Media Recorder usa las capturas que generan esos orígenes. |
| Plataforma compartida → Datos | Los orígenes MediaMTX escriben sus capturas en media-native-recordings. |

#### Relaciones entre elementos

##### Entrada, presentación y orquestación

| **Origen → destino** | **Propósito** |
| --- | --- |
| mobile-fe → WAF | Envía las solicitudes de la app por la entrada móvil. |
| WAF → Reverse Proxy Web / Reverse Proxy Móvil | Reenvía las solicitudes admitidas al Caddy que corresponde a la entrada por la que llegaron. |
| Reverse Proxy Web / Reverse Proxy Móvil → API Gateway | Aplican las reglas de su entrada y reparten solicitudes mediante round robin entre los Gateways sanos. |
| WAF → volumen waf-audit → waf-relay | El WAF escribe el registro de auditoría. El relay lee esos archivos y prepara los eventos que se enviarán a Auditoría. |
| waf-relay → Broker | Publica los eventos de seguridad y conserva el archivo pendiente hasta recibir confirmación. |
| API Gateway → web-fe (SSR) / web-spare (SSR) | Reenvía las solicitudes de páginas al SSR seleccionado. En B3, el controlador arranca y verifica la reserva antes de cambiar el destino que usan los Gateways. |
| web-fe (SSR) / web-spare (SSR) → API Gateway | Consulta agregados y otros datos de la API para renderizar las páginas. La reserva usa estos mismos servicios cuando entra en operación. |
| web-fe (SSR) / web-spare (SSR) → Consul | Con B4 habilitado, obtiene la lista de Gateways sanos para las lecturas de agregados. |
| Registrador de servicios → Consul | Inscribe o retira las instancias de Gateway según la configuración del operador. |
| Consul → API Gateway | Comprueba la salud de cada instancia y actualiza el registro que consulta SSR. |
| API Gateway → core-ms | Reenvía las operaciones de cuentas y canales, Catálogo, Discovery y las consultas administrativas que atiende Core. También usa sus datos para componer pantallas. |
| API Gateway → chat-ms | Enruta las consultas de historial y replay, las operaciones de moderación y la conexión de chat en vivo. |
| API Gateway → streaming-ms | Enruta las operaciones de emisión y las solicitudes HLS. Consulta el estado de las sesiones para componer pantallas. |
| API Gateway → vod-ms | Enruta operaciones de grabaciones y reproducción, consulta VOD para componer pantallas y reenvía la retirada administrativa. El Circuit Breaker protege la lectura de VOD de Explorar en cada réplica del Gateway. |
| API Gateway → notifications-ms | Enruta las consultas de bandeja y las operaciones de preferencias y dispositivos. |

Una página web sigue el recorrido **WAF → Reverse Proxy Web → API Gateway → Web SSR**. Cuando SSR necesita datos para renderizarla, hace su propia consulta al Gateway. Una consulta móvil de **Catálogo** sigue **WAF → Reverse Proxy Móvil → API Gateway → Core**. Para **Explorar**, el Gateway combina la información en vivo de Discovery con la lista de grabaciones de VOD. La ingesta RTMPS conserva su entrada de medios.

##### Dominio, mensajería y medios

| **Origen → destino** | **Propósito** |
| --- | --- |
| core-ms → audit-ms | Verifica el permiso de administrador y solicita la evidencia al Auditor. |
| core-ms → streaming-ms | Consulta información de emisiones que necesitan los canales y Watch Party. |
| chat-ms → core-ms / vod-ms | Consulta el contexto y los permisos de la sala, así como la información de las grabaciones necesaria para el replay. |
| streaming-ms → core-ms / chat-ms | Usa datos de cuentas, canales y preferencias de grabación de Core, y consulta información de Chat relacionada con la sesión. |
| vod-ms → core-ms | Usa información de cuentas y canales para sus operaciones privadas. |
| notifications-ms → core-ms | Consulta datos de los destinatarios y el contexto necesario para preparar avisos. |
| notifications-ms → Mailpit | Entrega por SMTP los correos del entorno local de pruebas, como los de recuperación de contraseña. |
| core-ms → Broker | Publica eventos de cuentas, seguimiento, recuperación de credenciales y auditoría. Consume eventos de emisión para actualizar Discovery. |
| chat-ms → Broker | Consume eventos de sesiones y de disponibilidad de grabaciones para manejar las salas y el replay. |
| streaming-ms → Broker | Publica eventos del ciclo de las emisiones y de Discovery. Consume cambios de estado de cuentas. |
| vod-ms → Broker | Consume eventos de sesiones, segmentos y cierre. Publica disponibilidad de grabaciones y eventos de auditoría. |
| media-recorder → Broker | Publica los eventos de segmentos confirmados y cierre de grabación. |
| notifications-ms → Broker | Consume eventos de emisiones, seguimiento, cuentas y recuperación. Publica y consume trabajos de entrega según el medio. |
| audit-ms → Broker | Consume y persiste los eventos de seguridad publicados por Core, VOD y waf-relay. |
| streaming-ms → MediaMTX | Usa los orígenes para controlar los medios y servir el HLS de la generación activa. |
| MediaMTX → streaming-ms | Solicita autorización de emisión al adaptador de medios. Streaming aplica las reglas de sesión y los cupos. |
| media-router → streaming-ms / Balanceador de medios | En C5, consulta el estado y la capacidad de los orígenes y ajusta cuáles pueden recibir conexiones nuevas. |
| Balanceador de medios → Orígenes MediaMTX | En C5, dirige las nuevas conexiones RTMPS a orígenes disponibles mediante least connections. |
| media-recorder → streaming-ms | Consulta el estado de la sesión, las generaciones y los datos que necesita para cerrar correctamente la captura. |
| media-recorder → media-native-recordings | Lee los archivos y el inventario de captura que escribe MediaMTX en el volumen compartido. |
| media-recorder → vod-ms | Entrega los segmentos y el índice para que VOD verifique los objetos y los guarde. |
| vod-ms → media-recorder | Solicita por su interfaz privada los bytes de los objetos autorizados de una grabación. |

Las llamadas directas permiten obtener una respuesta inmediata, por ejemplo para autorizar una emisión. Broker permite procesar eventos de forma asíncrona. Cuando Streaming anuncia que una emisión está disponible, Notificaciones consume el evento y prepara el aviso. Desde el punto de vista de la dependencia, **Notificaciones usa Broker**. En C&C, el evento se representa en la dirección en que se entrega.

##### Acceso a datos

| **Origen → almacén** | **Propósito** |
| --- | --- |
| core-ms → core-db | Persiste cuentas, canales, Catálogo y proyecciones de Discovery. PostgreSQL conserva la versión de referencia del Catálogo. |
| core-ms → object-db | Guarda imágenes de perfiles y canales como archivos locales en el perfil representado. |
| core-ms → catalog-cache | Conserva en Redis una copia temporal de la versión, las categorías y las etiquetas del Catálogo mediante Cache-Aside. |
| chat-ms → chat-db | Mantiene en Redis el estado de las salas, el historial reciente, las secuencias y las cuotas. |
| chat-ms → chat-pg | Conserva en PostgreSQL los mensajes durables que se consultan en el historial y el replay. |
| streaming-ms → live-db | Persiste el estado de las emisiones, las generaciones y los datos de control del adaptador de medios. |
| vod-ms → vod-db | Guarda los metadatos de las grabaciones, sus pistas de subtítulos y el estado de publicación. |
| vod-ms → vod-object-db | Escribe, verifica y administra los objetos definitivos de las grabaciones en MinIO. |
| media-recorder → vod-object-db | Lee los objetos cuando VOD solicita los bytes por la interfaz privada. VOD conserva la escritura de los objetos definitivos. |
| notifications-ms → notifications-db | Persiste avisos, preferencias y estados de entrega. |
| audit-ms → audit-db | Persiste los eventos de seguridad y registra las consultas autorizadas a la evidencia. |
| MediaMTX / media-recorder → media-native-recordings | MediaMTX escribe la captura nativa y su inventario. Media Recorder los lee para preparar la entrega a VOD. |

El Recorder conserva además su spool privado en media-recordings, donde guarda segmentos pendientes, puntos de control y el outbox. Ese espacio corresponde al adaptador **Clients / Spool** de su caja. media-native-recordings es el volumen de intercambio de capturas entre los orígenes y el Recorder.

#### Entrada e infraestructura

El WAF comparte el motor de inspección entre ambos clientes, pero recibe el tráfico Web y Móvil por entradas distintas. En el perfil integrado, el puerto predeterminado del anfitrión es **3445 para Web** y **3446 para Móvil**. Cada entrada reenvía por HTTPS a su propio Caddy. Así conservamos una política de inspección común y reglas de acceso específicas por cliente. Ambos Caddy balancean hacia las mismas dos réplicas del Gateway. En **Orquestación**, la caja **Broker** resume la capacidad de mensajería. El clúster y su balanceador se detallan en C&C y Despliegue.

#### Dependencias hacia capas superiores y entre capas no adyacentes

La pila parte de **Datos** y sube por **Plataforma compartida, Lógica, Orquestación, Entrada y seguridad y Presentación**. Ese orden permite ubicar las responsabilidades. Las dependencias de ejecución se explican según quién usa cada capacidad:

- **Orquestación y Presentación.** El Gateway usa Web SSR para atender páginas. Por su parte, SSR usa el Gateway para obtener los datos que renderiza y consulta Consul cuando el descubrimiento está habilitado.

- **Lógica y Orquestación.** Los servicios de dominio usan Broker para publicar o consumir eventos. Por ejemplo, Auditoría depende de Broker para leer los eventos de seguridad. Cada servicio conserva la decisión sobre cómo procesarlos.

- **Plataforma compartida y Lógica.** MediaMTX solicita a Streaming la autorización de una publicación. Streaming también usa las interfaces de MediaMTX para controlar la generación y recuperar el HLS correspondiente.

- **Lógica y Datos.** Los servicios usan directamente sus almacenes. Por ejemplo, Core consulta core-db cuando falta la copia de Catálogo en catalog-cache, y VOD guarda los objetos definitivos en vod-object-db.

Estos usos explican por qué describimos Vault TV como una **organización por capas con dependencias explícitas entre responsabilidades**. La pila resume las dependencias principales y el C&C permite seguir los recorridos en ambas direcciones.

#### Patrones utilizados

| **Patrón** | **Aplicación en Vault TV** |
| --- | --- |
| Arquitectura por capas | Las seis bandas separan la interfaz, el acceso, la coordinación de solicitudes, las reglas de dominio, la plataforma de medios y los datos. Un cambio en la presentación puede resolverse en Móvil o Web SSR mientras se mantengan los contratos que usan. |
| Reverse Proxy y API Gateway | Caddy aplica las reglas de entrada de cada cliente. El Gateway selecciona el destino y compone las respuestas que reúnen datos de varios dominios, como Explorar. |
| Load Balancer | Los dos Caddy distribuyen solicitudes entre las réplicas sanas del Gateway. En el perfil C5, HAProxy reparte las nuevas publicaciones RTMPS entre orígenes MediaMTX. |
| Replicación con reserva fría | B3 prepara web-spare con la misma imagen que Web SSR. La reserva se activa ante la caída del principal y conserva la sesión que valida Core. |
| Service Discovery | En B4, el Registrador inscribe los Gateways y Consul verifica su salud. Web SSR usa esa información para actualizar los destinos de sus lecturas de agregados. |
| Cluster | Broker agrupa el clúster de mensajería. Las colas de cuórum pueden elegir un nuevo líder y reanudar operaciones ante la pérdida de un nodo si se conserva la mayoría. |
| Circuit Breaker | Cada réplica del Gateway protege su lectura de VOD para Explorar. Si el circuito se abre, la pantalla puede seguir mostrando Discovery mientras se recupera VOD. |
| Cache-Aside | Core consulta el Redis de Catálogo y recupera los datos desde PostgreSQL ante un fallo de caché. Chat ya aplica una estrategia similar al resolver el estado de sus salas. |
| Arquitectura hexagonal y monolito modular | Streaming separa sus reglas de los adaptadores de entrada y salida mediante puertos. Core agrupa cuentas, canales, Catálogo, Discovery y Watch Party en módulos del mismo ejecutable, lo que permite compartir transacciones cuando una operación lo requiere. |

### Vista de descomposición

![Vista de descomposición](assets/p4/Vault-TV-P4-Descomposicion.jpeg)

La vista muestra cómo organizamos Vault TV en módulos y qué funcionalidades pertenecen a cada uno. El árbol contiene 6 módulos, 21 submódulos y 55 funcionalidades. La rama más detallada alcanza cinco niveles: desde Vault TV se llega a Cuentas y comunidad, luego a Cuentas, a Administración de cuentas y, finalmente, a la función de suspender y reactivar cuentas.

#### Elementos

**Sistema:** Vault TV, la raíz del árbol.

**Módulos:** Cuentas y comunidad, Streaming, Chat, VOD, Notificaciones y Auditoría de seguridad. Cada uno agrupa una responsabilidad principal, como gestionar las emisiones, conservar las grabaciones o consultar la evidencia de seguridad.

**Submódulos:** las partes en que se organiza cada módulo por dentro.

**Funcionalidades:** lo que el usuario o el sistema puede hacer con cada submódulo.

#### Relaciones

La única relación de esta vista es «es parte de», que en el diagrama se dibuja como una flecha del padre al hijo. Cada elemento tiene un único padre. Una funcionalidad puede depender directamente de un módulo cuando no necesita un submódulo, como «Retirar grabaciones por orden administrativa» en VOD. También un submódulo puede contener otro, como Cuentas con Administración de cuentas. Las flechas no representan llamadas ni flujo de datos; eso lo muestra la vista de componentes y conectores.

#### Patrones utilizados

**Descomposición por dominio de negocio:** separamos los módulos por área del negocio (emisión, chat, grabaciones, avisos) y no por tipo técnico, lo que permitió trabajar en paralelo.

**Monolito modular en Cuentas y comunidad (Core):** Cuentas, Canales, Catálogo, Explorar y Watch party son submódulos con fronteras claras dentro de un mismo ejecutable. Lo decidimos así porque comparten datos y algunas operaciones necesitan una sola transacción, como el registro, que crea la cuenta, el perfil y el canal al mismo tiempo.

Esta es una descomposición funcional, por lo que no incluye elementos técnicos como el API Gateway, el broker, la web o la aplicación móvil. Esos aparecen en la vista de componentes y conectores.

## Atributos de calidad

### Escenarios de seguridad

#### Canal Seguro

Un atacante conectado a la misma red que Vault tv intenta capturar el tráfico entre el navegador y el sistema, o entre dos servicios internos, para leer credenciales, cookies de sesión o datos de los usuarios.

![Escenario de Canal Seguro](assets/p4/escenario-canal-seguro.jpg)

Tácticas aplicadas:

- Cifrar datos: TLS en todas las conexiones, públicas e internas.

- Autenticar actores: cada cliente verifica el certificado y el nombre del servidor antes de enviar datos.

- Limitar la exposición: la única entrada pública es el WAF por HTTPS, no hay ningún puerto HTTP publicado.

- Verificar la integridad de los mensajes: TLS usa cifrado autenticado, así que un mensaje modificado en el camino se descarta.

#### Reverse Proxy

El navegador y la aplicación móvil de Vault TV usan un mismo origen HTTPS para acceder a los servicios publicados.

La fuente es un cliente de la LAN situado fuera de las redes de contenedores. Su estímulo es consultar catálogo y explorar, solicitar rutas reservadas o desconocidas e intentar conectarse directamente a los puertos de los proveedores. El artefacto comprende la entrada HTTPS, las reglas de Caddy y la publicación de puertos. Caddy actúa como Reverse Proxy, es decir, recibe las solicitudes de los clientes y las dirige al servicio interno correspondiente sin exponer directamente esos servicios. El entorno es la operación normal, con los servicios disponibles y el certificado validado con la CA del ensayo. Se espera que Caddy reenvíe las consultas válidas y rechace las rutas evaluadas, mientras los puertos de los proveedores permanecen privados. La medida esperada es 2 de 2 consultas con HTTP 200 y los datos correctos, 4 de 4 rutas con HTTP 404 de Caddy y 0 de 6 conexiones TCP directas.

![Escenario de Reverse Proxy](assets/p4/escenario-reverse-proxy.png)

Táctica aplicada:

- Limitar acceso: Caddy rechaza las rutas reservadas y retira las cabeceras de identidad de servicio enviadas por el cliente. La configuración del despliegue mantiene privados los puertos de los proveedores.

#### Segmentación de red

La fuente corresponde a un atacante que logró comprometer la instancia de Chat. Su estímulo radica en efectuar accesos directos hacia las bases de datos de Core, VOD y Auditoría, valiéndose de la resolución DNS o de direcciones IP conocidas. El artefacto comprende a dichos almacenes de datos, mientras que el entorno es el funcionamiento habitual del despliegue orquestado con Docker Compose, manteniendo la máquina anfitriona fuera del control del atacante. La respuesta proyectada consiste en bloquear tales intentos de comunicación, preservando el aislamiento y la disponibilidad de los datos para cada componente legítimo. Como medida de evaluación, se establece un 0 % de tráfico concedido desde Chat hacia almacenes no asignados y un 100 % de efectividad en las solicitudes originadas por sus respectivos servicios propietarios.

![Escenario de segmentación de red](assets/p4/escenario-segmentacion-red.png)

Mediante este escenario validamos el aislamiento requerido a nivel de infraestructura. Si bien Chat gestiona el flujo de mensajes e interactúa con determinadas APIs, sus casos de uso no justifican un canal directo hacia la persistencia de usuarios o de grabaciones. Permitir que la totalidad de los contenedores convivan en una misma red expondría recursos críticos en caso de una vulnerabilidad en este servicio.

Tácticas aplicadas:

- Limitar acceso: cada servicio se conecta únicamente a los segmentos de red estrictamente necesarios para el consumo de sus dependencias directas.

- Separar entidades: los almacenes de datos pertenecientes a diferentes dominios permanecen aislados en redes internas independientes.

- Limitar la exposición: las instancias de persistencia no mapean ni exponen sus puertos hacia el nodo anfitrión (host) y permanecen segregadas de la red de exposición de APIs.

#### Zero trust

Los patrones anteriormente mencionados protegen el perímetro, cifran el canal, dejan una sola entrada pública y separan redes. Zero Trust nace de que ninguno de estos toma en cuenta si un atacante ya controla un componente, por ejemplo por una dependencia del proyecto vulnerable. Si estar dentro de la red bastará para entrar, comprometer un solo componente daría acceso a los datos de todos. Por eso adoptamos Zero Trust en todo el sistema: ninguna conexión interna se acepta por su origen, todas presentan una identidad.

La definición corta de zero trust es “no confiar en la ubicación de red; autenticar cada acceso, autorizarlo con mínimo privilegio y verificarlo en cada conexión”

![Escenario de Zero trust](assets/p4/escenario-zero-trust.jpg)

La fuente es un atacante que ya controla un componente interno, sin las credenciales de los demás. Su estímulo es intentar conectarse directamente a los almacenes de datos y a las APIs privadas, saltándose los componentes de entrada. El artefacto son esos almacenes y APIs internas, y el entorno es la operación normal del sistema. La respuesta esperada es que cada componente rechace la conexión que no presenta una identidad válida y que, a una identidad válida, solo le conceda los permisos de su función. La medida que lo comprueba: el 100 % de los intentos sin credencial, con credencial incorrecta o con la de otro servicio se rechazan, y ninguna identidad obtiene permisos de más.

Tácticas aplicadas:

- Autenticar actores: cada conexión interna presenta su identidad: token por servicio

- Autorizar actores: cada entidad recibe solo sus permisos

- Limitar acceso: las APIs internas viven en listeners separados de los públicos y ningún servicio tiene permisos de configuración ni comandos administrativos.

- Separar entidades: una base y una credencial por servicio; ninguno conoce la de otro.

#### Security Logger y Auditor

Aparte de prevenir acciones indebidas, se requiere resguardar registros para analizar incidentes. Si en Vault tv un perfil no autorizado pretende modificar, divulgar o borrar la emisión grabada de otro canal, el sistema bloquea la acción. A su vez, el mecanismo de rastreo documenta el usuario involucrado, el contenido objetivo, la marca temporal y la respuesta generada.

La definición corta de los registros de auditoría de seguridad es “mantener una traza durable y auditable de los eventos críticos del sistema, detallando el sujeto, la acción, el recurso afectado, la fecha y el resultado obtenido”.

Dentro de la solución, los componentes Core y VOD persisten los eventos en sus almacenes locales previa publicación hacia RabbitMQ. Posteriormente, el servicio Logger procesa y guarda la traza en una base dedicada únicamente a auditoría, aplicando deduplicación ante reintentos de mensajería. La herramienta Auditor habilita su lectura mediante el módulo de administración, previo control de sesión y rol ADMIN ejecutado por Core.

![Escenario de Security Logger y Auditor](assets/p4/escenario-audit-logs.png)

La fuente es un usuario autenticado sin derechos sobre el contenido ni privilegios de administración. Su estímulo consiste en forzar cambios, la publicación o la eliminación del archivo. El artefacto abarca la grabación y la traza asociada, mientras que el entorno corresponde a la ejecución habitual del stack con la recolección de eventos activa. La respuesta proyectada requiere que VOD deniegue la solicitud y genere un registro inmutable con la identidad, operación, elemento objetivo, marca de tiempo, resultado y código de correlación para análisis posterior. Como medida de evaluación, cinco peticiones no válidas deben producir cinco denegaciones sin alteración del recurso y generar cinco registros atribuidos correctamente. Se establece una latencia máxima de dos segundos para la disponibilidad del evento tras la respuesta de la API.

Tácticas aplicadas:

- Mantener una pista de auditoría: asegurar la persistencia durable y correlacionada de eventos, contemplando reintentos y descarte de duplicados.

- Autorizar actores: verificar el rol ADMIN al procesar cada consulta de la bitácora.

- Limitar acceso: restringir la lectura interna exclusivamente al Auditor y aplicar privilegios de base de datos que impidan la edición o borrado de la información de auditoría.

#### WAF (Application Firewall)

El Proxy Inverso decide a dónde va cada petición, pero no mira qué trae. Una inyección SQL, un XSS o un path traversal llegaban al servicio, y su rechazo dependía solo del código de cada uno de los cinco runtimes (Java, Rust, Go, TypeScript). Un solo fallo de validación quedaba expuesto sin otra barrera. Además, el administrador no tenía forma de saber que la plataforma estaba siendo atacada.

![Escenario de WAF](assets/p4/escenario-waf.jpg)

La fuente es un atacante externo o un escáner automático. Su estímulo son peticiones HTTPS con carga maliciosa, como inyección SQL, XSS o path traversal. El artefacto es la entrada pública del sistema y las APIs que hay detrás de Caddy, en un entorno de operación normal con usuarios legítimos al mismo tiempo. La respuesta esperada es que el WAF rechace la petición con 403 antes de que llegue a cualquier servicio y registre el bloqueo para el administrador. La medida que lo comprueba: el 100 % de las peticiones que coinciden con las reglas OWASP CRS se bloquean, ninguna petición legítima se bloquea y cada bloqueo se ve en la consola de auditoría en 5 s o menos.

Tácticas aplicadas:

- Limitar el acceso: el WAF bloquea con 403 desde un puntaje de 5 y acota métodos y tamaños de las peticiones.

- Limitar la exposición: la única entrada pública es el WAF por HTTPS; ningún servicio se alcanza directamente desde fuera.

- Separar entidades: el WAF solo comparte la red edge con Caddy, y su relay solo alcanza al broker.

- Auditar: cada bloqueo queda como evento de seguridad visible en /admin/audit.

### Escenarios de Rendimiento y escalabilidad

#### Load Balancer

**Balanceo de carga del API Gateway**

Cuando un visitante abre Explorar en Vault TV, el API Gateway reúne las emisiones disponibles en Discovery y las grabaciones de VOD. Los Reverse Proxy Caddy de Web y Móvil usan round robin para repartir las solicitudes admitidas entre los Gateways sanos. La prueba usa la entrada Web para comparar el rendimiento con una y dos réplicas.

![Escenario de Load Balancer](assets/p4/escenario-load-balancer.png)

La fuente es un generador de carga k6 que representa a visitantes concurrentes. Su estímulo consiste en enviar solicitudes repetidas a GET /api/screens/explore desde un segundo equipo en la LAN. El artefacto comprende la entrada HTTPS, Caddy y el grupo de API Gateways que compone la pantalla. El entorno es la operación normal del despliegue local, con WAF y TLS activos, la misma carga y los mismos datos en ambas variantes. La respuesta esperada es que Caddy distribuya las solicitudes entre los Gateways sanos y que cada uno devuelva una pantalla completa, con Discovery disponible, la sección VOD válida y meta.partial=false. Como medida de respuesta, se compara la mediana de respuestas completas por segundo del mayor nivel elegible de cada variante. La meta interna es aumentar ese rendimiento al menos 15 %, con p95 ≤500 ms, menos de 1 % de errores y cero iteraciones descartadas.

**Táctica aplicada**

- Mantener múltiples copias de cómputo. Dos instancias del Gateway pueden componer pantallas al mismo tiempo y conservan el mismo contrato de respuesta.

#### Balanceo de conexiones de Broker

Los servicios de Vault TV se conectan al broker para publicar y consumir eventos. HAProxy les ofrece un único punto de entrada privado y distribuye las nuevas conexiones AMQPS entre los tres nodos mediante la política de menor número de conexiones activas (least connections).

![Escenario de balanceo de conexiones de Broker](assets/p4/escenario-balanceo-broker.png)

La fuente son los servicios productores y consumidores de eventos. Su estímulo es abrir varias conexiones AMQPS durante la publicación y el consumo concurrentes. El artefacto comprende el punto de entrada privado de mensajería, HAProxy y los tres nodos RabbitMQ. El entorno es el despliegue local con los tres nodos sanos. La respuesta esperada es que HAProxy asigne cada conexión nueva a un nodo alcanzable con el menor número de conexiones activas. Como medida de respuesta, se propone registrar el reparto de conexiones por nodo, los mensajes confirmados por segundo y la p95 de confirmación durante una carga fija.

**Táctica aplicada.**

- Mantener múltiples copias de cómputo: Los tres nodos de broker pueden atender conexiones AMQPS simultáneas y HAProxy selecciona el nodo que recibe cada nueva conexión.

#### Balanceo y escalado de orígenes MediaMTX

En el perfil de múltiples orígenes, los creadores usan la misma URL RTMPS para iniciar sus emisiones. HAProxy dirige las conexiones a los orígenes MediaMTX disponibles y un controlador solicita capacidad adicional a medida que se ocupan los cupos.

![Escenario de balanceo y escalado de orígenes MediaMTX](assets/p4/escenario-balanceo-mediamtx.png)

La **fuente** son varios creadores que transmiten por RTMPS. Su **estímulo** es iniciar una sexta emisión mientras cinco emisiones siguen activas en el primer origen. El **artefacto** comprende la entrada RTMPS, HAProxy, los orígenes MediaMTX y el controlador de escalado. El **entorno** es el perfil de múltiples orígenes, con cinco cupos por origen y un cupo global que permite la sexta emisión. La **respuesta** esperada es que el controlador solicite otro origen cuando quede un cupo libre o menos y que HAProxy pueda dirigir nuevas conexiones a ese origen cuando esté disponible, usando la misma URL. Como **medida de respuesta**, se espera obtener **seis emisiones con segmentos HLS reproducibles** y registrar el tiempo hasta que el origen adicional esté disponible y aparezca el primer segmento HLS de la sexta emisión.

**Tácticas aplicadas.**

- Mantener múltiples copias de cómputo: Cada origen agrega capacidad de ingesta y el controlador aumenta horizontalmente el número de instancias de MediaMTX según los cupos disponibles.

#### Cache-Aside

Durante la navegación en Vault TV, el cliente consulta el Catálogo para obtener las categorías y etiquetas que muestra en pantalla. Como muchas solicitudes piden la misma versión, Core guarda en Redis una copia temporal del Catálogo y la reutiliza mientras sigue vigente. PostgreSQL conserva los datos originales.

![Escenario de Cache-Aside](assets/p4/escenario-cache-aside.png)

La fuente son los usuarios virtuales de k6. El estímulo consiste en consultar repetidamente GET /api/taxonomy, como ocurre durante la navegación. El artefacto comprende la API de Catálogo de Core, Redis y PostgreSQL. El entorno es el despliegue habitual con dos Gateways. Se mantienen el mismo Catálogo y la misma carga al comparar la caché apagada con la caché caliente.

La respuesta esperada es que Core entregue la misma versión, categorías y etiquetas en ambas variantes. Con la caché activa, Core reutiliza la copia de Redis cuando hay un acierto y consulta PostgreSQL cuando necesita recuperarla. La medida de respuesta es una reducción de al menos 50 % en las consultas SQL por respuesta válida. También se registran los aciertos de caché, las respuestas válidas por segundo, los errores y la latencia p95.

**Táctica aplicada**

- Mantener múltiples copias de datos: Core conserva en Redis una copia de lectura del Catálogo para evitar repetir la consulta SQL cada vez que un usuario pide las mismas categorías y etiquetas.

### Escenarios de Confiabilidad

#### Replicación

Si el servidor que renderiza las páginas de Vault TV se detiene, el usuario puede perder acceso a la interfaz web aunque las API sigan disponibles. Para recuperar las páginas, preparamos web-spare, una segunda instancia de Web SSR que usa la misma imagen y permanece detenida durante la operación normal. La sesión se conserva en Core, por lo que la reserva puede validarla con la misma cookie.

![Escenario de replicación](assets/p4/escenario-replicacion.png)

La fuente es un usuario autenticado que consulta Explorar y su perfil. El estímulo es la detención de Web SSR principal mientras el usuario sigue solicitando páginas. El artefacto comprende la instancia principal, la reserva y el selector privado que usan los Gateways para enviar las solicitudes de HTML. El entorno es el despliegue local con dos Gateways y la reserva inicialmente detenida.

La respuesta esperada es que el controlador detecte la caída, arranque la reserva, verifique su identidad TLS y compruebe que puede renderizar una página. Después cambia el selector para que ambos Gateways le envíen las nuevas solicitudes. La medida de respuesta es recuperar el HTML correcto de Explorar y del perfil, con la misma sesión, en 60 s o menos desde el primer fallo de página. Una segunda consulta debe confirmar que la reserva sigue atendiendo

**Táctica aplicada.**

- Redundant Spare: Vault TV prepara una segunda instancia de Web SSR, web-spare, con la misma imagen que la principal. La reserva permanece detenida durante la operación normal. Si la principal falla, el controlador arranca la reserva y verifica que puede renderizar páginas. Después, los Gateways le envían las nuevas solicitudes. El usuario conserva su sesión porque esta se guarda en Core. Esta modalidad se denomina Cold Spare porque la instancia de reserva se arranca después de detectar el fallo.

#### Service Discovery

Para renderizar una pantalla, Web SSR consulta agregados del API Gateway. En el perfil de P4, Consul mantiene el registro de las instancias y comprueba su salud. Cada proceso SSR consulta ese registro para decidir a cuál enviar sus lecturas internas cuando un Gateway se detiene, vuelve o se retira por mantenimiento.

![Escenario de Service Discovery](assets/p4/escenario-service-discovery.png)

La fuente es un fallo de un Gateway o una intervención del operador. El estímulo consiste en detener, reincorporar, retirar del registro o inscribir una instancia mientras Web SSR sigue atendiendo páginas. El artefacto comprende Web SSR, su cliente de descubrimiento, el registrador, Consul y el grupo gateway-api. El entorno es el despliegue local con dos Gateways, el SSR principal activo y la reserva detenida.

La respuesta esperada es que Web SSR actualice su lista sin reiniciarse y envíe las lecturas a las instancias sanas. La medida de respuesta es dejar de elegir la instancia en 15 s o menos desde su parada o retirada, y completar la primera lectura en 15 s o menos desde que Consul marque sana una instancia incorporada o recuperada.

**Tácticas aplicadas:**

- Ping/echo: Consul pide /healthz a cada Gateway por HTTPS cada 3 s y, si no recibe respuesta en 2 s, lo marca como fallido.

- Reconfiguración (Reconfiguration): SSR reparte sus lecturas solo entre las instancias sanas que le entrega Consul, sin reiniciarse.

- Reenvío continuo (Nonstop forwarding): si Consul cae, SSR sigue atendiendo con la última lista conocida hasta que vence a los 15 s.

#### Cluster

Los servicios de Vault TV publican y consumen eventos en RabbitMQ, entre ellos los eventos de seguridad que guarda Auditoría. Con un solo nodo, su caída detendría esos eventos. Por eso RabbitMQ corre como un clúster de tres nodos con colas quorum: cada cola tiene una réplica en cada nodo y uno de ellos es el líder. Si cae el líder, los dos nodos restantes conservan la mayoría y eligen otro. HAProxy ofrece un único punto de entrada broker, y los clientes se reconectan por él.

![Escenario de Cluster](assets/p4/escenario-cluster.png)

La fuente es una falla del nodo RabbitMQ que lidera la cola audit.waf. El estímulo es la terminación abrupta de ese nodo mientras se publican eventos de seguridad. El artefacto comprende los tres nodos RabbitMQ, sus colas quorum, HAProxy y el consumidor de Auditoría. El entorno es la operación normal en un anfitrión, con los tres nodos sanos, TLS entre nodos y un volumen por nodo.

La respuesta esperada es que los dos nodos restantes conserven la mayoría, elijan un nuevo líder y sigan confirmando publicaciones, y que Auditoría guarde cada evento confirmado una sola vez. Cuando el nodo vuelve, se reincorpora y la cola recupera sus tres réplicas. La medida de respuesta es que el 100 % de los eventos confirmados antes, durante y después de la caída llegue a Auditoría sin duplicados, que la serie publicada durante la caída se confirme y audite en 30 s o menos, y que el clúster vuelva a tres réplicas con las colas vacías.

**Tácticas aplicadas:**

- Repuesto redundante (Redundant spare), en su versión de redundancia activa: las tres réplicas de cada cola quorum reciben cada mensaje y cualquiera puede asumir el liderazgo.

- Heartbeat: los nodos intercambian mensajes periódicos y detectan la pérdida de un miembro.

- Reconfiguración (Reconfiguration): los dos nodos restantes eligen un nuevo líder y siguen atendiendo la cola.

- Resincronización de estado (State resynchronization): el nodo que vuelve recibe los mensajes que le faltan y la cola regresa a tres réplicas.

- Reintento (Retry): los productores reintentan desde el outbox con el mismo ID y los clientes se reconectan por HAProxy.

#### Circuit Breaker

Explorar pide en paralelo la lista de VOD y las emisiones de Discovery. Si VOD falla, la pantalla ya responde parcial, pero cada visita vuelve a llamar a VOD y, si VOD no contesta, espera los 3 s del presupuesto. Con el Circuit Breaker, cada réplica del Gateway deja de llamar a VOD tras cinco fallos seguidos y responde Explorar al instante con Discovery. Pasados 15 s, deja pasar una sola sonda para saber si VOD volvió. Este es el patrón definido por el equipo.

![Escenario de Circuit Breaker](assets/p4/escenario-circuit-breaker.png)

La fuente es el servicio VOD, que deja de responder o rechaza conexiones. El estímulo son lecturas de Explorar que fallan por 5xx, conexión rechazada o agotamiento de los 3 s. El artefacto es la lectura de VOD del agregado Explorar en cada réplica del API Gateway. El entorno es la operación normal con dos Gateways detrás de Caddy y visitas continuas a Explorar.

La respuesta esperada es que, tras 5 fallos consecutivos, la réplica abra el circuito, deje de llamar a VOD y responda Explorar con meta.partial=true y Discovery disponible. A los 15 s deja pasar una sola sonda y, si VOD responde, vuelve a la pantalla completa. La medida de respuesta es cero llamadas ordinarias a VOD con el circuito abierto, 100 % de respuestas 200 parciales con Discovery, una sonda por intervalo, latencia de 50 ms o menos con el circuito abierto y regreso a la pantalla completa en 15 s o menos después de restaurar VOD.

**Tácticas aplicadas:**

- Timeout: cada lectura a VOD tiene un presupuesto de 3 s; agotarlo cuenta como fallo.

- Detección de excepciones (Exception detection): cada réplica cuenta como fallo las respuestas 5xx, los cuerpos inválidos y las conexiones rechazadas; los 4xx no cuentan porque VOD sí respondió.

- Degradación elegante (Graceful degradation): con el circuito abierto, Explorar responde 200 con la sección de VOD no disponible y Discovery completo.

### Resultados de rendimiento y escalabilidad en AWS

Este apartado documenta los dos escenarios de rendimiento y escalabilidad del Prototipo 4. El primero aplica el patrón Load Balancer en la entrada al API Gateway. El segundo aplica Cache-Aside al Catálogo público. El perfil de AWS incluye también mediciones de Web SSR, Chat con HLS en paralelo y transporte HLS aislado.

#### Resultados de la campaña

| **Ensayo** | **Resultado observado** |
| --- | --- |
| A1 · Balanceo de Explorar | Reparto cercano a 50/50. Una y dos réplicas alcanzaron 600 respuestas completas/min en el criterio formal. La mejora fue 0 % frente a la meta de 15 %. |
| A2 · Caché del Catálogo | Entre 89,74 % y 99,56 % menos consultas SQL por respuesta válida. Se superó la meta de 50 % en los cuatro niveles probados. |
| Web SSR · Página de canal | El p95 superó 2 s a 300 VU, todavía con 0 % de errores. A 600 VU, el 37,15 % de los intentos falló. |
| Chat con HLS | 25 lectores y 5 clientes HLS sin fallos de entrega. El primer escalón con fallos fue el de 100 lectores y 15 clientes HLS. |
| HLS aislado | 25 clientes transfirieron 55,86 Mbit/s sin errores HTTP. A 100 clientes, el error HTTP subió a 77,38 %. |

#### Entorno y método de medición

Se usaron ocho instancias EC2 m7i-flex.large de 2 vCPU y 8 GiB cada una en us-east-2a. Siete alojaron la aplicación y una ejecutó k6 y las fuentes FFmpeg. La carga transitó por la entrada HTTPS real, con WAF, Caddy y Gateway. Generador y servicios se comunicaron por red privada en la misma zona. La versión de aplicación fue f715bbb2d3884f4f6c6f6460f000c49157f528c5, desplegada con once imágenes de ECR fijadas por digest.

A1 y A2 usaron una IP del generador. SSR y HLS aislado usaron seis IP privadas asignadas en EC2. El WAF conservó los límites de 100 solicitudes/s y 512 conexiones por cliente, y Discovery su cuota de 600 solicitudes/min. La campaña usó cuentas y emisiones ficticias, con video de prueba 720p30 H.264/AAC de aproximadamente 2,3 Mbit/s por fuente.

Una tasa por minuto se normaliza con la duración de la muestra. VU significa usuario virtual y mide concurrencia. Los percentiles p50, p95 y p99 indican en cuánto tiempo se completó el 50 %, 95 % y 99 % de las observaciones de cada serie. La banda naranja marca el intervalo entre el último nivel sin errores y el primer nivel con error. La rodilla de una curva aparece cuando la latencia sube y el rendimiento útil empieza a crecer poco o cae. Las cinco figuras se basan en las 41 mediciones publicadas de estas series.

#### A1 · Balanceo del API Gateway

Escenario y táctica. Ante tráfico creciente en GET /api/screens/explore, Caddy distribuye las solicitudes en round robin entre Gateways saludables. Usa /healthz para comprobar el estado de cada réplica. En AWS se mantuvieron el conjunto de datos, el WAF, la cuota de Discovery y la caché apagada. Se probaron 480, 600 y 720 solicitudes/min con una y dos réplicas, tres repeticiones por combinación y ventanas de 60 s tras el calentamiento y la espera de la cuota.

Se contó como válida una respuesta HTTP 200 con Discovery disponible, VOD disponible o vacío, el identificador de la petición y meta.partial=false. El arnés correlacionó los parciales por requestId y los contó como fallos. La comparación formal exigía p95 ≤500 ms, errores <1 % y cero iteraciones descartadas en las tres repeticiones de cada nivel.

| **Oferta (sol./min)** | **Completas/min, 1 y 2 réplicas** | **p95 mediano, 1 réplica (ms)** | **p95 mediano, 2 réplicas (ms)** | **Rango de error** |
| --- | --- | --- | --- | --- |
| 480 | 481,0 | 14,75 | 14,86 | 0 % |
| 600 | 600,0 | 14,48 | 14,29 | 0 a 0,1664 % |
| 720 | 600,0 | 14,29 | 14,26 | 16,67 a 16,78 % |

![A1 · Balanceo del API Gateway](assets/p4/resultado-a1-balanceo.png)

Figura 1. A1 compara la mediana y el rango de tres corridas. El reparto de la primera réplica osciló entre 49,90 % y 50,10 % cuando estuvieron las dos activas.

##### Análisis de resultados

480/min fue el último nivel sin errores en todas las corridas. A 600/min hubo un parcial en dos de las tres corridas por configuración. A 720/min el rendimiento útil se quedó en 600/min y los parciales coincidieron con HTTP 429 de la dependencia Discovery. La cuota compartida explica el techo observado en Explorar. La meta de +15 % quedó sin cumplir y la capacidad de los Gateways fuera de esa cuota quedó sin determinar.

#### A2 · Caché del Catálogo público

Escenario y táctica. Las solicitudes repetidas a GET /api/taxonomy pueden reutilizar una instantánea de categorías, etiquetas y versión. Core consulta un Redis dedicado con Cache-Aside. Si encuentra la instantánea, la reutiliza. Si falta o Redis resulta inaccesible, consulta PostgreSQL. El diseño aplica un vencimiento de 5 s e invalida la instantánea cuando cambia la versión.

Se fijaron dos Gateways y el mismo Catálogo. La serie comparó caché apagada y caliente a 1, 5, 10 y 25 VU, con pausa de 500 ms, 30 s de calentamiento y 120 s de medida por punto. Se verificaron contenido, orden y versión. El indicador principal divide las consultas SQL de instantánea y versión por las respuestas válidas.

| **VU** | **Válidas observadas** | **Válidas/min** | **p95 (ms)** | **SQL/válida** | **Reducción SQL** |
| --- | --- | --- | --- | --- | --- |
| 1 | 235 → 234 | 117 → 117 | 14,36 → 15,27 | 1,0000 → 0,1026 | 89,74 % |
| 5 | 1.164 → 1.169 | 581 → 583 | 24,05 → 18,15 | 1,0000 → 0,0231 | 97,69 % |
| 10 | 2.334 → 2.316 | 1.163 → 1.155 | 24,79 → 29,68 | 1,0000 → 0,0104 | 98,96 % |
| 25 | 5.707 → 5.652 | 2.841 → 2.814 | 45,11 → 54,42 | 1,0000 → 0,0044 | 99,56 % |

![A2 · Caché del Catálogo público](assets/p4/resultado-a2-cache.png)

Figura 2. Las flechas de la tabla van de caché apagada a caliente. Los ocho puntos tuvieron 0 % de errores y contadores consistentes. La caché caliente registró 24, 27, 24 y 25 consultas SQL, respectivamente.

##### Análisis de resultados

La tasa de aciertos subió de 89,74 % a 99,56 %. El p95 bajó a 5 VU y aumentó en los otros tres niveles. La serie acredita la reducción de trabajo de PostgreSQL y deja abierta la capacidad máxima del Catálogo. La lectura fría, de una sola petición tras el vencimiento, y la repetición suplementaria quedaron fuera de los ocho puntos publicados.

#### Web SSR · Página de canal

k6 pidió GET /channels/{handle} y verificó el HTML servido. Cada VU esperó un segundo entre iteraciones. La prueba fue aislada, con cinco escalones de 120 s y un límite de espera HTTP de 5 s. Se registraron los conteos de la ventana, tasas por minuto y latencia de las respuestas válidas y de todos los intentos.

| **VU** | **Intentos** | **Válidas** | **Válidas/min** | **p95 válido (ms)** | **p95 total (ms)** | **Error** |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 117 | 117 | 58 | 37,29 | 37,29 | 0 % |
| 25 | 2.917 | 2.917 | 1.446 | 60,67 | 60,67 | 0 % |
| 100 | 11.255 | 11.255 | 5.578 | 151,98 | 151,98 | 0 % |
| 300 | 13.011 | 13.011 | 6.379 | 3.192,70 | 3.192,70 | 0 % |
| 600 | 13.505 | 8.488 | 4.099 | 4.902,86 | 5.000,95 | 37,15 % |

![Web SSR · Página de canal](assets/p4/resultado-ssr-canal.png)

Figura 3. La banda de 300 a 600 VU marca el paso de 0 % de errores al primer fallo. Los percentiles del gráfico se calculan sobre las respuestas válidas.

##### Análisis de resultados

Entre 100 y 300 VU se observa una rodilla estimada. Con tres veces la concurrencia, el rendimiento útil creció 14,36 % y el p95 pasó de 152 ms a 3,19 s. 100 VU fue la última carga que cumplió el presupuesto de p95 ≤2 s del arnés. A 600 VU hubo 5.017 intentos sin código HTTP y ningún HTTP 429. El rendimiento útil cayó 35,74 % frente a 300 VU.

Con 300 y 600 VU, el p95 de la CPU del WAF rondó el 90 % y el 91 % de las dos vCPU del host, respectivamente. La CPU media del generador fue de 12,74 % y 10,10 %. El uso del WAF sugiere presión en el borde. La contribución de cada componente requiere una prueba que lo aísle.

#### Chat en vivo · Carga compartida con HLS

En una sala se ofrecieron **1.200 mensajes/min por WebSocket** con 25 emisores y se comprobó el ACK del servidor y la entrega a cada lector. Los cinco escalones duraron 120 s cada uno, con 2.400 mensajes ofrecidos por escalón. La concurrencia HLS subió en paralelo sobre cinco fuentes compartidas y el mismo recorrido por el borde.

| **Lectores** | **HLS en paralelo** | **Entregas/min** | **p95 (ms)** | **Entregas faltantes** | **Sin ACK** | **Error de entrega** |
| --- | --- | --- | --- | --- | --- | --- |
| 5 | 1 | 6.000 | 23 | 0 | 0 | 0 % |
| 25 | 5 | 30.000 | 50 | 0 | 0 | 0 % |
| 100 | 15 | 119.850 | 98 | 300 | 3 | 0,125 % |
| 300 | 50 | 84.750 | 207 | 550.500 | 1.835 | 76,46 % |
| 600 | 100 | 0 | Sin datos | 1.440.000 | 2.400 | 100 % |

![Chat en vivo con HLS](assets/p4/resultado-chat-hls.png)

Figura 4. El objetivo de entregas/min es 1.200 × lectores. Los conteos de faltantes y de ACK corresponden a toda la ventana. A 600 lectores el percentil queda indefinido porque no hubo entregas.

##### Análisis de resultados

La mezcla pasó del último nivel sin errores, **25 lectores**, al primer fallo a **100 lectores**, donde faltaron tres ACK y 300 entregas respecto a las 240.000 esperadas. Se registraron cero duplicados en los cinco escalones y rechazos STREAMING_UNAVAILABLE y CHAT_READ_ONLY bajo carga. El déficit incluye mensajes rechazados por el servidor, así que el conteo por sí solo no acredita pérdida de mensajes confirmados.

El p95 fue inferior a 1 s en los niveles con entregas. El arnés también exigía completar todas las entregas de la mezcla Chat/HLS.

#### HLS · Transporte aislado

Se repitió el transporte HLS con el cliente corregido en **cinco escalones de 60 s**, con cinco fuentes RTMPS y sin Chat en paralelo. El cliente descargó manifiestos y segmentos nuevos, adquirió leases de espectador y los renovó con heartbeats. Los intentos iniciales de la mezcla, que volvían a solicitar segmentos de una ventana previa, quedaron excluidos de esta curva.

| **Clientes** | **Peticiones** | **Tráfico útil (Mbit/s)** | **p95 HTTP (ms)** | **Error HTTP** | **Pausas** | **Leases** |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 166 | 2,26 | 84,83 | 0 % | 0 | 1 |
| 10 | 1.473 | 22,77 | 302,71 | 0 % | 0 | 10 |
| 25 | 2.239 | 55,86 | 744,78 | 0 % | 0 | 25 |
| 100 | 3.536 | 3,76 | 2.286,25 | 77,38 % | 399 | 100 |
| 300 | 10.723 | 3,78 | 3.470,68 | 90,86 % | 329 | 99 |

![HLS · Transporte aislado](assets/p4/resultado-hls-transporte.png)

Figura 5. El p95 mide peticiones HTTP de medios, incluidas las que fallaron. Una pausa indica más de 5 s sin un segmento nuevo en el cliente de transporte.

##### Análisis de resultados

El intervalo de deterioro fue de **25 a 100 clientes**. A 100, el tráfico útil cayó 93,27 % respecto a 25 clientes. Hubo 2.736 peticiones fallidas, 2.731 con HTTP 404. A 300, fallaron 9.743 peticiones, en su mayoría con HTTP 503 (8.884). No se observaron 429. El p95 de CPU del WAF rondó el 86 % a 300 clientes, mientras que la CPU media del generador fue de 5,63 %. La causa de los fallos no se puede aislar con esta serie.

El transporte comprueba descarga de medios y leases. El requisito de inicio de reproducción se evalúa con el primer fotograma decodificado en un reproductor.

### Interoperabilidad

Vault TV no tiene un emisor propio. El creador transmite con OBS Studio u otro codificador compatible con RTMPS, y el espectador reproduce con el reproductor HLS de su plataforma: hls.js en la web, Media3 (ExoPlayer) en Android y AVPlayer en iOS. El escenario comprueba que estos sistemas externos funcionan con Vault TV sin modificarlos.

#### Escenario de interoperabilidad

![Escenario de interoperabilidad](assets/p4/escenario-interoperabilidad.png)

Un creador emite con OBS Studio, un programa que no forma parte de Vault TV, usando la URL RTMPS y la clave que le muestra el Estudio de emisión. MediaMTX recibe el flujo cifrado y pide autorización a streaming-ms, que valida la clave, abre la sesión y la publica cuando comprueba que se puede reproducir. El espectador, en otra sesión del navegador y sin la cuenta del creador, la ve por HLS en la página del canal a través de la entrada pública (waf, reverse-proxy y api-gateway). Al detener OBS, la emisión deja de estar disponible y la sesión se cierra tras 30 s de espera por si OBS se reconecta.

OBS y el reproductor funcionan sin modificarlos ni instalar complementos, porque usan formatos estándar. En una prueba local con OBS a 1280×720 y 30 fps (commit a72b751), el primer segmento HLS llegó al espectador 37,1 s después de iniciar la transmisión, y al detener OBS la emisión dejó de estar disponible en 0,14 s.

#### Recorrido en la vista de componentes y conectores

Ingesta: broadcast-client (OBS) → RTMPS → balanceador de medios → media-server o media-origin-1 → REST → streaming-ms (adaptador de medios).

Reproducción: navegador o aplicación móvil → HTTPS → waf → reverse-proxy web o móvil → api-gateway → streaming-ms (HLS) → media-server.

#### Tácticas arquitectónicas aplicadas

Las tácticas siguen el capítulo 7 de Bass, Clements y Kazman (4.ª edición), donde la interoperabilidad se trata dentro de la integrabilidad.

Adherirse a estándares (limitar dependencias): la ingesta usa RTMPS y la reproducción usa HLS, así que cualquier codificador y cualquier reproductor que cumplan esos protocolos sirven sin código propio. Entre componentes se usa HTTP con JSON y contratos documentados, sin bibliotecas compartidas entre lenguajes (RNF-046 y RNF-047).

Usar un intermediario (limitar dependencias): OBS no se conecta con streaming-ms: entrega el flujo al balanceador de medios, que lo pasa a un origen MediaMTX. El espectador tampoco llega a MediaMTX: pide la página y el HLS a la entrada pública, que los envía por el api-gateway. Si se cambia o se agrega un servidor de medios, los clientes no lo notan.

Adaptar la interfaz (adaptar): el adaptador de medios de streaming-ms convierte el aviso HTTP de autorización de MediaMTX en el contrato de ingesta del servicio y expone el HLS de MediaMTX bajo la ruta /hls/ de cada sesión. Oculta la ruta interna que contiene la clave del creador y solo entrega sesiones en vivo y reproducibles. MediaMTX no se modifica.

Orquestar (coordinar): streaming-ms fija el orden de la ingesta: autoriza la clave, registra la fuente, comprueba que el flujo se puede reproducir y solo entonces publica la sesión y su evento en RabbitMQ. De ese evento dependen Explorar, Chat, VOD y Notificaciones.

#### Patrones arquitectónicos aplicados

Wrapper (envoltorio): se aplica en el adaptador de medios de streaming-ms, alrededor de los orígenes MediaMTX. Traduce la autorización y el HLS interno de MediaMTX a los contratos de streaming-ms. Los demás componentes y los clientes nunca usan la interfaz de MediaMTX.

API Gateway: se aplica en el api-gateway (dos réplicas), detrás del waf y los reverse-proxy. Es la única entrada del espectador. Arma la pantalla de reproducción con los datos de streaming-ms y de los demás dominios y enruta el HLS. La web y la aplicación móvil reciben la misma interfaz sin conocer los servicios internos.

El nombre «adaptador» viene del patrón Adapter, que es un patrón de diseño. A nivel de arquitectura, ese papel corresponde al patrón Wrapper.

## Prototipo

### Instrucciones para descargar y ejecutar el prototipo

#### Prerrequisitos

- Git.

- Docker Desktop con Docker Compose 2.24.4 o superior.

- Python 3.12 o superior.

- OpenSSL.

- Al menos 30 GB de espacio disponible para Docker.

#### Descargar los artefactos

```bash
git clone https://github.com/SWARCH-1A/streaming.git
cd streaming
```

#### Construir y ejecutar el sistema

```bash
python3 infra/local/dev.py init
python3 infra/local/dev.py build
python3 infra/local/dev.py up
python3 infra/local/dev.py status
```

Después de iniciar los servicios, acceder a:

```text
https://localhost:3445
```

La aplicación móvil usa su propia entrada, `https://localhost:3446`: el mismo WAF y un reverse proxy
independiente hacia el API Gateway ([ADR-040](docs/adr/ADR-040-entrada-por-cliente.md)).

Para detener el sistema:

```bash
python3 infra/local/dev.py down
```


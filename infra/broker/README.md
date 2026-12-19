# Broker P2: eventos y trabajos durables

RabbitMQ es un componente interno compartido. La selección y sus límites están en
[ADR-016](../../docs/adr/ADR-016-rabbitmq-eventos-p2.md). El stack local integra las nueve familias P2: ciclo,
Discovery, segmentos/cierre, seguimiento, cuentas, disponibilidad VOD, entregas y recuperación.
Los workers VOD y Notificaciones procesan sus trabajos con almacenes propios; SMTP usa Mailpit.
La entrega push real conserva la [dependencia de provisión/adaptadores](../../apps/mobile/PUSH.md).
Las dieciocho suscripciones con efecto se aprovisionan desde el registro neutral (ADR-027/028).

## Arranque

Desde la raíz, en Linux/macOS o WSL, con los requisitos del README principal:

Los comandos habituales incluyen RabbitMQ automáticamente:

    python3 infra/local/dev.py init
    python3 infra/local/dev.py build
    python3 infra/local/dev.py up
    python3 infra/local/dev.py status

Abrir https://localhost:3445 con la CA local confiada según la
[guía de certificados](../local/certificados.md). Se conservan las cuentas, sesiones y volúmenes
existentes. Para detener este perfil conservando los datos:

    python3 infra/local/dev.py down

Al actualizar una instalación HTTP P1, detener las emisiones antes de cambiar de transporte.
init conserva contraseñas/volúmenes y añade certificado/credenciales/definiciones en el estado local ignorado.
Repetirlo actualiza la definición sin rotar las claves existentes. Los perfiles de aceptación
default/load bajo infra/p1 conservan HTTP y sus datos separados. El indicador --broker se
acepta por compatibilidad; el perfil local ya lo incluye en todas sus operaciones.

El perfil añade tres nodos RabbitMQ con nombres estables y un volumen distinto por nodo. El primer
nodo conserva `rabbit@broker` y `broker-data` para facilitar la migración desde la instalación
anterior. HAProxy presenta el destino privado `broker` por AMQPS y distribuye conexiones nuevas
entre nodos; los clientes reconectan con sus políticas actuales. Los nodos solo comparten la red
interna `broker-cluster`; los productores llegan por redes de aplicación separadas. HAProxy resuelve
las direcciones de los tres nodos mediante el DNS interno de Docker y vuelve a consultarlas cada
cinco segundos en los backends AMQPS y management HTTPS; recrear un nodo con otra IP no requiere
reiniciar el balanceador. Los nodos se hablan entre sí por TLS mutuo (`inter-node-tls.conf`,
certificado `broker-node.crt` que `init` genera si falta). Al actualizar un clúster que se hablaba
sin TLS hay que detenerlo completo (`down`, que conserva los volúmenes) y volver a subirlo. broker-ops es una herramienta efímera con perfil tools; no cuenta como componente de negocio. No publica AMQP ni
administración en el host. Cada dominio conserva su almacén privado. HTTP sigue para
contexto/reconstrucción, WebSocket para mensajes al cliente y HLS para video.
`dev.py up` inicia primero los tres nodos, espera la membresía, importa usuarios/vhost/ACL y
completa las réplicas de cuórum antes de iniciar los productores. Usa el gestor para el primer
arranque; un `docker compose up` directo omite ese paso de provisión.
build prepara también la imagen de operación para que esté disponible antes de una caída.
Core/Streaming/Chat/VOD/Notificaciones reintentan conexión de forma independiente. Cuentas
publica trabajos de recuperación sin depender de SMTP; Notificaciones persiste sus intentos
en PostgreSQL y entrega mediante STARTTLS. El arranque completo incluye ambos servicios.
El comando up espera a los servicios con healthcheck y a Web/API antes de
declarar listo el entorno. Las operaciones de dominio no esperan el ACK de todos los consumidores.
En status, el broker debe alcanzar healthy. AMQP usa TLS en el puerto interno 5671 y
administración HTTPS en 15671; ambos permanecen dentro de la red Docker. La configuración
declara solo management.ssl para desactivar administración HTTP; management.tcp.port no
admite el valor none. El script de operación se instala como broker_ops.py para conservar
el acceso al módulo operator de la biblioteca estándar Python.
El healthcheck usa el usuario rabbitmq para evitar crear una cookie Erlang de root durante
un arranque lento.

Para revisar el arranque y las conexiones:

    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml logs --tail=100 broker-1 broker-2 broker-3 broker-lb live core chat

## Fallos, métricas y DLQ

Las publicaciones se reintentan desde el outbox, con ID/body estables. Core confirma después de
su transacción SQL; Chat conserva los mensajes en PostgreSQL y coordina el vivo mediante Redis
según ADR-024. Una copia pendiente de Chat no detiene a Core.
Un resultado desconocido puede repetirse; no se promete exactly-once de transporte.

Hay tres reintentos diferidos (1/5/30 s), luego DLQ; un mensaje inválido/conflictivo va directamente
a DLQ. El envelope permanece intacto. La transferencia a retry/DLQ se confirma antes del ACK
del origen. No hay expiración automática de responsabilidades pendientes.

Los siguientes comandos usan la credencial de operador privada y verifican TLS:

    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml run --rm broker-ops metrics
    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml run --rm broker-ops inspect --subscription core.lifecycle
    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml run --rm broker-ops redrive --subscription core.lifecycle --event-id EVENT_ID --reason "Dependencia recuperada"
    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml run --rm broker-ops close --subscription core.lifecycle --event-id EVENT_ID --reason "Incidencia resuelta y reconciliada"

inspect devuelve metadatos del primer mensaje sin retirarlo. redrive/close buscan el ID
seleccionado entre las primeras 256 entregas DLQ. Las demás quedan sin ACK y vuelven al cerrar
la conexión. La reentrega quorum puede mover la cabecera; nunca se actúa sobre otro ID.
Redrive publica únicamente
a la suscripción original, con confirmación; si falla antes del ACK la entrega vuelve a DLQ.
Un envelope sin ID válido se identifica para la operación mediante el hash de su cuerpo.
La auditoría se sincroniza en broker-audit antes de confirmar retiro. No modificar un payload
usando el mismo ID para eludir deduplicación.

metrics muestra pendientes, entregados sin ACK y timestamp de cabecera cuando está disponible.
Los servicios registran eventId/correlationId/consumer, resultado, edad e intentos; Streaming
conserva sus métricas de backlog/edad de outbox. Supervisar DLQ no vacía, edad >5 s en estado
nominal, crecimiento del inbox y límites de disco/memoria/colas.

## Persistencia y recuperación

`broker-1`, `broker-2` y `broker-3` conservan sus nombres, cookie Erlang, volúmenes y versión
compatibles. `down` conserva los tres volúmenes; `reset` los elimina y solo procede sobre datos
desechables. Las colas quorum mantienen mayoría ante la caída de un nodo, pero la instalación
Compose aloja los tres contenedores en un único anfitrión: prueba la pérdida de un nodo lógico y no
la pérdida del host, su disco o su zona.

Para backup consistente, detener productores/consumidores y los tres nodos, respaldar
`broker-data`, `broker-data-2`, `broker-data-3`, `broker-audit` y los almacenes de cada servicio
junto al estado privado/certificados. Restaurar los tres nombres, cookie, secretos y versión
compatible; arrancar el clúster antes de los servicios. `backup.py restore --start` también adapta
respaldos P3/P4 de antes del clúster: genera cookie/credenciales y material TLS que falten en la
copia aislada, traduce la imagen histórica `broker` a los tres miembros con la misma versión y
reconcilia la topología/quórum antes de iniciar productores. No copia en caliente el directorio de
datos de un nodo como garantía de recuperación.

Los inbox P2 guardan identidad/hash sin TTL automático, separados de los inbox P1 de una hora/
24 horas. Se exige compactación coordinada antes de ampliar carga/retención. El archivo Chat P2 y su replay usan PostgreSQL propio según ADR-024. Su aceptación se
ejecuta mediante captura RTMPS/replay y retirada con proveedores reales, además de la prueba del broker.

## Contratos y evidencia

    python3 contracts/check_p2.py
    python3 contracts/check_p2.py --event /ruta/a/envelope.json
    python3 -m unittest discover -s infra/p1 -p 'test_*.py'
    python3 -m unittest discover -s infra/broker -p 'test_*.py'
    python3 infra/broker/smoke_test.py
    python3 infra/broker/cluster_recovery_test.py --output /tmp/c5-rabbit-recovery.json

La prueba smoke requiere Docker, Python 3.12 y OpenSSL. Crea una red, certificados,
credenciales, imagen de operación y volúmenes desechables con nombre aleatorio. No publica
puertos ni modifica el proyecto local. Comprueba el arranque con la configuración del repo,
CLI de operación, TLS y ACL negativas, suscripciones independientes, filtros, persistencia
de un envelope P2 al reiniciar RabbitMQ, inspect/redrive/close, auditoría y métricas de colas.
Al terminar retira sus recursos; si falla conserva diagnósticos privados en la ruta temporal
indicada. Esta prueba acredita infraestructura; no ejecuta efectos de negocio en Core/Chat.
El workflow Broker regression ejecuta esta prueba y compila la imagen Streaming con su
Cargo.lock, para detectar incompatibilidades del adaptador AMQP. También ejecuta las pruebas
de puertos de repositorio y transacciones PostgreSQL de Core/Discovery con compilación limpia,
incluidos fallos después del efecto y antes de completar el inbox P2.

`cluster_recovery_test.py` construye un clúster aislado de tres nodos con TLS, tres volúmenes
desechables, un endpoint HAProxy y el servicio Auditor real. Publica fixtures WAF con confirmación
antes, durante y después de matar el líder de `audit.waf`; consulta Auditoría por `correlationId`,
compara los IDs confirmados con las filas persistidas, comprueba la deduplicación por ID, el drenaje
y la recuperación 3 → 2 → 3. La fase de mayoría exige que toda la serie durante la caída alcance
Auditoría en ≤30 s. Solo ensaya caída de nodo lógico en un anfitrión; no reemplaza una prueba de
fallo físico multi-zona ni una conciliación con eventos reales aportados por C6.
El resultado ejecutado está en `evidence/c5-rabbitmq-recovery.json`: 15/15 IDs confirmados
conciliados sin duplicados, 13.920 ms para confirmar y auditar la serie durante la caída, y tres
réplicas restauradas con las colas drenadas. Se tomó antes del cifrado entre nodos (`370ab07`).

Repetición en `f715bbb`, con el cifrado entre nodos, el 14-dic-2026 en WSL con Docker Desktop:
`evidence/c5-rabbitmq-recovery-f715bbb.json`. 15/15 IDs conciliados sin duplicados, 9.337 ms
para la serie durante la caída, nuevo líder `rabbit@broker-3` y retorno a tres réplicas con las
colas drenadas. Una corrida anterior en el mismo commit abortó: tras la caída, el consumidor de
Auditoría registró dos reconexiones y la serie no llegó a Auditoría dentro de los 25 s de espera
de la prueba. No se reprodujo en la repetición; queda como riesgo de reconexión por observar.

El registro neutral conserva once tipos/dieciocho suscripciones con schemas ejecutables.
El contrato de recuperación permite publicar desde Cuentas a `notifications.recovery.email`;
su consumidor y la entrega STARTTLS están implementados por Notificaciones. La solicitud Web,
correo real, enlace canónico y apertura del formulario se verificaron contra Mailpit local.
El código de cada servicio valida su contrato. Los criterios de recuperación/ACL/frescura
de SPEC-17 siguen sujetos a ejecución integrada; arrancar el contenedor no acredita esos criterios.

## Actualización de suscripciones antiguas

Tras `init`, `build` y `up`, las instalaciones anteriores a ADR-027 pueden conservar dos colas
sin consumidor. Retirarlas con motivo explícito, exclusivamente para estos nombres:

    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml run --rm broker-ops retire --subscription chat.account --reason "ADR-027: autorización HTTP vigente por envío"
    docker compose --env-file infra/p1/.state-local/environment.env -f compose.yaml -f infra/broker/compose.yaml run --rm broker-ops retire --subscription core.vod --reason "ADR-027: catálogo consultado directamente en VOD"

La operación rechaza consumidores activos y suscripciones vigentes. Guarda los bytes originales,
propiedades AMQP, hash, cola, fecha y motivo en `/audit/retired-subscriptions.jsonl` (0600), dentro
del volumen `broker-audit` incluido en backup. Sincroniza antes del ACK y elimina solo colas vacías
sin consumidores. No imprime cuerpos. Si se interrumpe, repetir; un ACK perdido puede duplicar
el registro privado. Las colas quorum se comprueban vacías y sin consumidores inmediatamente
antes de borrarlas; no ejecutar otro operador/redrive sobre estas dos suscripciones mientras
se retiran. Conservar el archivo para recuperación operativa y no importarlo en otra
suscripción. Importar definiciones por sí solo no elimina bindings antiguos.

## Auditoría de seguridad P3

El registro añade security.audit.core.v1 / security.audit.vod.v1 / security.audit.waf.v1 y
audit.core / audit.vod / audit.waf. El usuario `waf` (relay del WAF, ADR-032) solo publica su routing key.
`dev.py up` recrea el broker cuando cambian sus definiciones, porque RabbitMQ solo las importa al arrancar.
Core y VOD solo publican su propia routing key; la identidad audit consume ambas suscripciones
y escribe únicamente sus retry/dead exchanges. No administra topología ni lee otras colas.
`init` genera la identidad nueva y actualiza definiciones sin rotar credenciales existentes;
`dev.py up` reconcilia el clúster y aplica las definiciones antes de arrancar sus consumidores.
[SPEC-25](../../docs/spec-p3/spec_25_security_audit.md).

# Vault TV · Proyecto de Criptografía y Seguridad de la Información

Este laboratorio demuestra cinco controles de seguridad de Vault TV sobre el entorno local de P4. Cada demostración es un script `sh` que envía solicitudes reales al sistema y muestra en la terminal lo que se envió, lo que respondió el sistema y si el resultado cumple el requisito.

Los lineamientos del curso piden implementar requisitos no funcionales (RNF) de seguridad y diseñar casos de prueba que los verifiquen. Cada demostración es el caso de prueba de un RNF. Los identificadores `RNF-SEG-xx` pertenecen a este proyecto y no alteran la numeración RNF-001…RNF-051 del catálogo de Arquitectura.

## Requisitos no funcionales de seguridad

### RNF-SEG-01 · Inyección SQL y XSS

- RNF-SEG-01.1: el sistema rechaza con 403 las solicitudes con una carga de inyección SQL.
- RNF-SEG-01.2: el sistema rechaza con 403 las solicitudes con una carga XSS.
- RNF-SEG-01.3: el rechazo ocurre antes de la lógica de negocio, en la URL y en el cuerpo JSON.
- RNF-SEG-01.4: cada rechazo queda en Auditor con su `requestId` y la clasificación `SQL_INJECTION` o `XSS`.
- RNF-SEG-01.5: las solicitudes legítimas siguen funcionando y el texto con `&` o `<` se muestra escapado.

### RNF-SEG-02 · Almacenamiento de claves y recuperación con token de un solo uso

- RNF-SEG-02.1: la contraseña se guarda solo como hash Argon2id con sal.
- RNF-SEG-02.2: pedir la recuperación responde igual exista o no la cuenta.
- RNF-SEG-02.3: el token es aleatorio, vale 30 minutos y se guarda solo como hash SHA-256.
- RNF-SEG-02.4: el token se usa una sola vez; el segundo uso se rechaza.
- RNF-SEG-02.5: al cambiar la clave, la sesión y la contraseña anteriores dejan de funcionar.

### RNF-SEG-03 · TLS y canal de transporte seguro

- RNF-SEG-03.1: las entradas web y móvil atienden solo por HTTPS con TLS 1.2 o 1.3 y un certificado válido.
- RNF-SEG-03.2: el cliente rechaza un certificado de una CA desconocida o emitido para otro nombre.
- RNF-SEG-03.3: el puerto HTTPS no atiende HTTP plano.
- RNF-SEG-03.4: el servidor rechaza TLS 1.1 y los cifrados débiles.
- RNF-SEG-03.5: el servidor envía HSTS.
- RNF-SEG-03.6: la conexión de Core con PostgreSQL también va cifrada.

### RNF-SEG-04 · Segmentación de red y pérdida de control de acceso

- RNF-SEG-04.1: PostgreSQL de Core solo es alcanzable desde Core (red interna exclusiva, sin puerto publicado).
- RNF-SEG-04.2: el WAF, los proxies y los Gateways no alcanzan la base de datos.
- RNF-SEG-04.3: las redes de datos no tienen salida a Internet.
- RNF-SEG-04.4: una operación protegida exige sesión válida.
- RNF-SEG-04.5: una cuenta no modifica el canal de otra, y el rechazo no cambia el estado.
- RNF-SEG-04.6: las funciones de administración solo responden a administradores.

### RNF-SEG-05 · Límite de solicitudes

- RNF-SEG-05.1: Identity permite como máximo 5 inicios de sesión fallidos por identificador en 15 minutos.
- RNF-SEG-05.2: superado el límite responde 429 `RATE_LIMITED` con `Retry-After`, incluso con la clave correcta.
- RNF-SEG-05.3: el WAF limita la tasa por cliente y entrada (100 solicitudes por segundo, ráfaga de 400) y responde 429 al exceso.
- RNF-SEG-05.4: el límite se cuenta por entrada; la entrada móvil sigue atendiendo mientras la web está saturada.
- RNF-SEG-05.5: al bajar la tasa, el sistema vuelve a atender con normalidad.

## Cómo ejecutar

Necesitas Docker, `curl`, `jq` y `openssl`. Desde la raíz del repositorio:

1. Levanta el entorno local de P4 (si ya está arriba, sáltate este paso):

   ```sh
   python3 infra/local/dev.py up
   ```

2. Ejecuta una demostración:

   ```sh
   sh labs/criptografia/01-inyeccion.sh
   sh labs/criptografia/02-credenciales.sh
   sh labs/criptografia/03-tls.sh
   sh labs/criptografia/04-segmentacion-acceso.sh
   sh labs/criptografia/05-limite-solicitudes.sh
   ```

3. O ejecuta las cinco seguidas, con un resumen al final:

   ```sh
   sh labs/criptografia/exposicion.sh
   ```

4. Para guardar la salida de cada demostración como respaldo:

   ```sh
   sh labs/criptografia/exposicion.sh --guardar
   ```

   Crea un `.txt` por demostración en `labs/criptografia/resultados/`. Ese directorio contiene la ejecución de respaldo de esta entrega.

Opciones de los scripts:

- `--pausa`: espera Enter entre pasos. Sirve para exponer en vivo y comentar cada solicitud.
- `--sin-color`: desactiva los colores.
- `--guardar`: solo en `exposicion.sh`. Guarda la salida sin colores.

Cada script termina con código 0 si todas sus comprobaciones pasan y con 1 si alguna falla. Si el entorno no responde, termina con 3 e indica cómo levantarlo.

Los scripts leen la dirección y la CA del estado local (`infra/p1/.state-local`). Para apuntar a otro despliegue se pueden definir `VAULT_ORIGIN`, `VAULT_MOBILE_ORIGIN`, `VAULT_CA` y `VAULT_PROYECTO` (nombre del proyecto Docker Compose, por defecto `streaming-local`).

## Qué hace cada script

01-inyeccion.sh

1. Envía una consulta legítima y comprueba el 200.
2. Envía `' OR 1=1--` y un `UNION SELECT` en la URL. El WAF responde 403.
3. Envía una clave equivocada normal (401, la evalúa Core) y luego una inyección en el JSON del login (403, la corta el WAF).
4. Envía `<script>` en la URL y `<img onerror>` en la descripción de un canal. Comprueba que el canal no cambió.
5. Consulta Auditor con el `requestId` de cada 403 y comprueba la clasificación.
6. Guarda un texto legítimo con `&` y `<` y comprueba que la página pública lo muestra escapado.

02-credenciales.sh

1. Registra una cuenta ficticia y consulta en PostgreSQL el hash Argon2id.
2. Pide la recuperación de una cuenta inexistente y de la real. Las dos respuestas son iguales.
3. Lee el correo en Mailpit y compara el SHA-256 del token con lo guardado en la base (vigencia de 30 minutos).
4. Usa el token: 204 la primera vez, 422 la segunda. Un token inventado también da 422.
5. Comprueba que la sesión y la contraseña anteriores dan 401 y que la nueva funciona.

03-tls.sh

1. Negocia TLS con `openssl s_client` en las dos entradas y muestra versión, cifrado y verificación.
2. Intenta conectar con una CA falsa y con un nombre de servidor incorrecto. Ambas conexiones se cortan.
3. Envía HTTP plano al puerto HTTPS (400) y muestra la cabecera HSTS.
4. Ofrece solo TLS 1.1 y solo un cifrado débil. El servidor los rechaza.
5. Consulta `pg_stat_ssl` para ver que Core usa TLS hacia PostgreSQL.

04-segmentacion-acceso.sh

1. Lista las redes Docker, cuáles son internas y quién está conectado a cada una.
2. Intenta llegar a PostgreSQL desde el anfitrión, el WAF, el proxy y un Gateway. Todos fallan. Core sí llega.
3. Comprueba que la base no tiene salida a Internet.
4. Intenta modificar el canal de otra cuenta sin sesión (403), con un token inventado (401) y con otra cuenta (403). Comprueba que el canal no cambió. El propietario sí puede (200).
5. Abre el panel de administración sin sesión (401), con una cuenta común (403) y con una administradora (200).

05-limite-solicitudes.sh

1. Hace 5 intentos de login con clave equivocada (401). El sexto da 429 con `Retry-After`. La clave correcta también da 429.
2. Lanza 2500 solicitudes en paralelo contra la entrada web. Cuenta los 200 y los 429 y muestra una respuesta 429.
3. Durante la inundación consulta la entrada móvil, que sigue en 200.
4. Espera unos segundos y comprueba que la entrada web vuelve a responder 200.

## Cómo leer la salida

- `→` es una solicitud enviada: método, URL, cabeceras y cuerpo.
- `←` es la respuesta recibida: estado HTTP, tiempo, cabeceras relevantes y cuerpo.
- `⛁` es una consulta a PostgreSQL dentro del contenedor.
- `[oculto]` reemplaza contraseñas y tokens. Se muestran solo sus primeros caracteres.
- Cuando el cuerpo es largo se muestra una vista resumida y la salida lo indica.
- `[ OK ]` es una comprobación que pasó. `[FALLO]` es una que no.

## Notas

- El entorno es local y las cuentas son ficticias (`dueno_…`, `intruso_…`, `clave_…`). Las demostraciones 01 y 04 reutilizan cuentas guardadas en `labs/criptografia/.estado/`, que git ignora.
- El sistema limita las altas a 10 por hora y por IP, y las operaciones de recuperación a 10 cada 15 minutos por IP. Las demostraciones 02 y 05 crean una cuenta nueva en cada ejecución, y la 02 gasta 5 operaciones de recuperación. Caben unas cinco pasadas completas por hora y no conviene repetir la 02 más de dos veces en 15 minutos. Si se agota el cupo, el script falla con un 429 y hay que esperar. No conviene reintentar en bucle: cada reintento puede gastar un alta.
- La demostración 05 deja bloqueada por 15 minutos la cuenta que crea. No afecta a otras cuentas.
- La inundación de 05 afecta solo a la IP del equipo que ejecuta el script, y su efecto dura unos segundos.
- Las respuestas incluyen la cabecera HSTS dos veces (una la añade Caddy y otra el WAF). Es un detalle de la configuración actual, no un fallo de los scripts.

## Trazabilidad

| Requisito | Arquitectura | Riesgo OWASP Top 10:2025 |
| --- | --- | --- |
| RNF-SEG-01 | RNF-030, [ADR-031](../../docs/adr/ADR-031-waf-modsecurity-crs.md), [ADR-032](../../docs/adr/ADR-032-evidencia-waf-auditor.md) | A05 Inyección |
| RNF-SEG-02 | RNF-026, RNF-029, [SPEC-01](../../docs/spec-p2/spec_01_auth.md) | A04 Fallas criptográficas, A07 Fallas de autenticación |
| RNF-SEG-03 | RNF-025, [certificados](../../infra/local/certificados.md) | A04 Fallas criptográficas |
| RNF-SEG-04 | RNF-027, RNF-028, [ADR-030](../../docs/adr/ADR-030-segmentacion-red.md) | A01 Control de acceso, A02 Configuración |
| RNF-SEG-05 | RNF-031, [ADR-031](../../docs/adr/ADR-031-waf-modsecurity-crs.md) | Abuso y disponibilidad |

Los RNF están definidos en el [catálogo de requisitos](../../docs/catalogo_requisitos.md).

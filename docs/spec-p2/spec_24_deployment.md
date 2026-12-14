# SPEC-24 — Despliegue, datos y operación P2

**Prioridad:** P2. **Responsable:** Integración / responsables de componentes. **Estado:** ensamblaje local implementado; recuperación real verificada; aceptación transversal en curso.
**RF:** Todos los recorridos incluidos en P2. **RNF:** RNF-001…010, 015…024, 025, 041…051.

## 1. Contexto y problema

La entrega debe poder construirse y operarse desde un checkout limpio con componentes,
almacenamiento persistente y evidencia de los mínimos académicos y recorridos integrados.

## 2. Definición del componente

Ensamblaje de Gateway, SSR, Core, Streaming/Media, Chat, VOD, Notificaciones, broker y almacenes.
Móvil se compila/instala en su plataforma. S3, SMTP y push son dependencias externas configurables.

## 3. Historia de usuario

Como integrante/evaluador, quiero desplegar el sistema, identificar sus procesos y comprobar
qué se recupera o deja de estar disponible al detener un componente.

## 4. Alcance

Contenedores de servidor, redes, dominio HTTPS, configuración, secretos, volúmenes, health,
readiness, backups, recuperación, comandos y artefacto académico. Perfil local sencillo con
S3 compatible; MinIO es el proveedor local fijado por ADR-022; el tamaño de disco se dimensiona para builds y grabaciones.

## 5. Requisitos funcionales

- Desplegar cada unidad de servidor con ciclo de vida independiente y rutas internas privadas.
- Persistir datos/colas/objetos conforme a sus garantías; no usar almacenamiento efímero como archivo final.
- Acreditar dos presentaciones, seis componentes lógicos, comunicación/orquestación, cuatro datos con relacional/NoSQL, asincronía y cinco lenguajes.
- Publicar instrucciones completas de build/run/stop/health/backup/restore y provisión externa.

## 6. Criterios de aceptación

- [ ] CA-01: desde checkout limpio, comandos documentados construyen y levantan servidores y permiten instalar Android.
- [x] CA-02: dominio HTTPS sirve SSR/API/WS/HLS; rutas y credenciales internas no están expuestas.
- [ ] CA-03: S3 externo conserva todas las calidades; el perfil local usa endpoint configurable compatible sin forzar proveedor de producción.
- [ ] CA-04: reiniciar servicios/broker con volúmenes conserva cuentas, VOD, mensajes confirmados, bandeja e intenciones pendientes.
- [x] CA-05: backup/restore demuestra datos y referencias de objetos consistentes; se distingue volumen conservado de recuperación tras pérdida.
- [ ] CA-06: readiness detecta dependencias necesarias y health distingue proceso vivo de capacidad de atender, sin filtrar secretos.
- [ ] CA-07: inventario acredita mínimos con artefactos ejecutados y criterio docente; no cuenta módulos Core como procesos o el broker como BD de negocio.
- [ ] CA-08: logs/métricas permiten seguir requestId/eventId/deliveryId, cola/DLQ y fallos parciales sin tokens ni payloads privados.
- [ ] CA-09: los recorridos de SPEC-15 funcionan con dependencias detenidas y después de recuperarlas.
- [x] CA-10 (P3): cada almacén solo admite conexiones desde sus propietarios; Gateway/SSR no
  alcanzan bases ni broker y la API de Auditor queda fuera de la mensajería general.
  La aceptación verifica tanto DNS como IP directa y conserva las dependencias necesarias.
- [ ] CA-11 (P4, nube): desde el estado de Terraform y un commit fijado, `infra/cloud/deploy.py all`
  levanta el sistema en las instancias EC2 con todos los nodos en el mismo commit. `check` acredita la
  entrada del navegador (3445) y la móvil (3446) por HTTPS con un certificado de confianza pública.
- [ ] CA-12 (P4, nube): si se detiene la instancia del SSR primario, los Gateways que siguen activos
  seleccionan la reserva en otra instancia y la entrada pública vuelve a mostrar la página en ≤60 s.
- [ ] CA-13 (P4, nube): desde fuera de la VPC solo se alcanzan 3445/3446 (WAF) y 11938 (RTMPS), y SSH
  solo desde las direcciones de los operadores. Ningún trabajador recibe la llave de la CA ni credenciales
  de servicios que no ejecuta. La regresión de seguridad de P3 se repite sobre el commit entregado.

## 7. Diseño técnico y datos

Configuración por unidad: dirección de escucha, URL interna de dependencias, credenciales de
servicio por permiso, broker y consumidor, almacén propio, endpoint/bucket/prefijo S3 cuando
aplique, origen Web, URLs públicas, SMTP y adaptadores push. Los nombres concretos se documentan
con su implementación; un placeholder no acredita un comando ejecutable.

Secretos fuera de Git, logs y assets SSR/móvil. Contenedores con redes/listeners públicos mínimos;
S3 y bases tienen credenciales por responsabilidad. Política de almacenamiento de Chat y motores
VOD/Notificaciones deben soportar recuperación y el inventario de cuatro componentes de datos.
Bases lógicas dentro de un solo motor no se cuentan automáticamente como componentes distintos.

El despliegue completo aplica [ADR-030](../adr/ADR-030-segmentacion-red.md): pertenencia
explícita a redes por API, mensajería, medios, SMTP y almacén. Cada PostgreSQL/Redis comparte
únicamente su red interna con el proceso propietario; MinIO admite VOD, el grabador lector y
el inicializador. Auditor tiene redes separadas de datos, consulta con Core y conexión al broker.
La [matriz de redes](../p3/segmentacion-red.md) define los miembros del despliegue integrado.
En P4 el perfil raíz agrega una red interna exclusiva de los reverse proxies (navegador y móvil) y los Gateways. La CA local
firma las hojas de ambas réplicas. El operador selecciona una o dos con el mismo manifiesto y el
mismo origen web. La publicación de puertos se mantiene en el WAF, la ingesta y Mailpit.
La zona API conserva `default`, su IPAM y las IP fijas confiables; no admite almacenes.
La red interna `presentation` conecta SSR con los Gateways y anuncia su alias `gateway-api`.
Las bridges conservan TLS, tokens y ACL para las conexiones entre sus miembros.
El perfil de ensayo B3 añade una reserva fría de Web SSR a `presentation`. Web principal
y reserva comparten la versión de imagen y tienen identidades TLS distintas. El anfitrión
arranca la reserva y conmuta un selector privado compartido por los Gateways. El sondeo,
el ensayo de fallo y el retorno se documentan en [B3](../../labs/p4-b3/README.md).

El perfil de ensayo B4 (`infra/local/compose.service-discovery.yaml`) añade un servidor
Consul, su trabajo de aprovisionamiento y un registrador. La red interna `discovery` une
solo esos tres contenedores, los dos Gateways y los dos SSR. Consul expone HTTPS en 8501
sin publicarlo en el anfitrión, con certificado de la CA local, ACL que niegan por defecto
y gossip cifrada. `infra/local/discovery_config.py` genera una sola vez los secretos y
deriva un archivo para cada contenedor. El servidor único es un punto de falla del
registro y comparte anfitrión con los demás servicios. Véase
[ADR-036](../adr/ADR-036-descubrimiento-gateway-consul.md) y [B4](../../labs/p4-b4/README.md).
Se activa en el perfil local con `python3 infra/local/dev.py up --service-discovery`.

La aceptación reproducible está en [las pruebas de segmentación](../../tests/integration/network-segmentation/README.md).

En P4, `catalog-cache-data` conecta solo Core y `catalog-cache`. El Redis de Catálogo
exige TLS, identidad y ACL limitadas. Su puerto permanece privado. El contenido es
descartable y se reconstruye desde PostgreSQL, por lo que queda fuera de los volúmenes
durables del respaldo. El procedimiento de restauración arranca con la caché apagada.
Véase [ADR-034](../adr/ADR-034-cache-aside-catalogo.md).

El dominio usa HTTPS. Local conserva autenticación y aislamiento con un arranque sencillo;
el perfil completo se ejecuta con `python3 infra/local/dev.py init/build/up/status`. Se documenta qué
servicios requieren credenciales/provisión externa y qué pruebas se realizaron con S3 local.

La entrada HTTPS la publica el WAF (ModSecurity v3 + OWASP CRS en modo bloqueo, ADR-031), que la
reenvía cifrada a un reverse proxy Caddy; los proxies no publican puertos. Hay una entrada por tipo de
cliente ([ADR-040](../adr/ADR-040-entrada-por-cliente.md)): el WAF escucha en el puerto del navegador
(`P1_HTTPS_PORT`, 3445) y en el de la app móvil (`P1_MOBILE_HTTPS_PORT`, 3446), y el listener que aceptó
la conexión elige el proxy. `proxy` (navegador) sirve Web SSR y la API; `proxy-mobile` tiene su propia
configuración (`Caddyfile.mobile`), solo lleva a los Gateways lo que usa la app y no tiene ruta a Web SSR.
WAF y proxies comparten solo la red de borde `edge`, con subred propia (`LOCAL_EDGE_SUBNET`) e IP fijas
(`LOCAL_WAF_IP`, `LOCAL_EDGE_PROXY_IP`, `LOCAL_EDGE_MOBILE_PROXY_IP`): el WAF no alcanza ningún servicio sin
pasar por un proxy, y cada Caddy solo acepta `X-Forwarded-For` de la IP del WAF. Los Gateways confían en
las dos IP de ingreso (`LOCAL_INGRESS_PROXY_IP`, `LOCAL_INGRESS_MOBILE_PROXY_IP`). `init` elige la subred libre
y añade el puerto, el origen (`MOBILE_ORIGIN`) y las IP del proxy móvil sin rotar secretos; una restauración
elige otra para su copia, genera la entrada móvil si el respaldo no la tiene y, con una copia anterior a
ADR-031, reconstruye la configuración de borde compatible con las imágenes de P3.

El modo local predeterminado publica solo en loopback. La acción explícita `dev.py lan` permite
clientes de la misma red: publica únicamente las entradas HTTPS del WAF, fija un origen canónico por nombre
Bonjour/IP privada y añade sus SAN al certificado de entrada conservando la CA y los secretos.
El navegador usa `WEB_ORIGIN` y la app `MOBILE_ORIGIN`, en el mismo host y puertos distintos. WS y URLs
multimedia son relativas al origen por el que entró cada cliente (`STREAMING_PUBLIC_HLS_BASE_URL=/`), de modo
que la app nunca recibe un enlace hacia la entrada del navegador. Los alias se redirigen a su propia entrada;
hosts ajenos se rechazan. RTMPS/Mailpit siguen en loopback y los listeners privados no se publican.
`lan --loopback` revierte la exposición sin borrar datos; una restauración arranca en loopback aunque el
backup fuera LAN.

`infra/local/backup.py` crea un backup consistente con parada global del proyecto local y
reinicio de los contenedores que estaban activos. Incluye los doce volúmenes: cinco PostgreSQL,
Redis, RabbitMQ, MinIO, dos almacenes de imágenes Core y dos buffers Media. Copia configuración,
certificados y secretos privados, con hashes SHA-256, directorio 0700 y archivos 0600. El archivo
nunca se incluye en Git. La restauración verifica todos los hashes antes de crear volúmenes
nuevos y rechaza destinos existentes; entrega un mapa Compose de esos volúmenes. No modifica
la instalación original ni confunde conservar un volumen con restaurarlo desde un archivo.
Al arrancar un respaldo P3/P4 anterior al clúster, la copia aislada completa el cookie, las
credenciales/definiciones y los certificados RabbitMQ que falten, reutiliza la imagen histórica
`broker` para los tres miembros para mantener compatibilidad de versión y reconcilia el clúster
antes de levantar sus consumidores.

Ningún almacén interno acepta clientes anónimos. El Redis de Chat usa el ACL `chat-redis.acl` y
`CHAT_REDIS_PASSWORD`, que genera `init` sin rotar los demás secretos (ADR-029); una instalación
anterior repite `init` antes de `up`, y Compose se detiene si falta la credencial. El backup copia el
ACL, que solo guarda el hash de la contraseña, y al restaurar un backup anterior a ADR-029 se crea una
credencial propia para la copia. La copia conserva los permisos de la instalación: certificados, llaves
y ACL que se montan en contenedores quedan legibles dentro del directorio 0700, y `ca.key` y
`environment.env` quedan en 0600. Mailpit, el capturador de correos local, es la excepción de desarrollo.

## 8. Dependencias y contratos de integración

Cada servicio entrega build, comando, configuración de ejemplo sin secretos, health y volumen.
SPEC-17 provee broker/topología/recuperación; SPEC-18, runtime SSR; SPEC-19, build móvil;
SPEC-14/20, almacenes y proveedores. [Arquitectura](../arquitectura_c4_cnc_despliegue.md) mantiene
C&C, despliegue, capas y descomposición alineados con ese inventario.

## 9. Decisiones y preguntas abiertas

P2-07/09/10/12 tienen productos/motores aceptados en ADR-016/022/024/020.
P2-18 conserva la clasificación docente del Gateway; P2-13, provisión y adaptadores push reales. No se inventa
un sexto dominio solo para completar un diagrama.

## 10. Verificación

Ejecutar arranque limpio, reinicio individual, broker/consumidor detenido y restauración.
Registrar inventario de lenguajes por fuente/artefacto, de procesos por contenedor/runtime y de
datos por componente real. El artefacto Markdown/PDF incluye equipo, nombre, logo, descripción,
cuatro vistas, elementos/conectores/estilos y comandos probados, con cierre de código el 30 de
octubre, entrega 2 de noviembre y presentación 3 de noviembre.

El inventario local ejecutado incluye dos presentaciones (Web SSR y KMP Android/iOS), seis
unidades de lógica (Core, Streaming, Chat, VOD, Notificaciones y Gateway de agregación), cinco
lenguajes (Java, Rust, Go, TypeScript, Kotlin), cinco PostgreSQL privados, Redis y MinIO.
El broker es mensajería y MediaMTX es transporte/procesamiento de medios. Los 19 servicios
persistentes arrancan con volúmenes; `minio-init` es un inicializador efímero. El criterio docente
sobre Gateway como lógica no puede certificarse mediante el inventario técnico.

## 11. Esfuerzo, riesgos y consecuencias

Esfuerzo L transversal. La dependencia de S3/SMTP/push y las decisiones de motores deben
resolverse pronto; la evidencia debe separar configuración local, despliegue externo e iOS real.

La verificación del 2026-11-03 restauró los doce volúmenes y la configuración en un proyecto
independiente con `backup.py restore --start`; arrancó los cinco PostgreSQL y los 19 servicios
persistentes. El runner `tests/integration/p2-recovery/run.py` comprobó login, metadatos/timeline,
replay moderado y frames decodificados del VOD servido desde los objetos MinIO restaurados.
La instalación original y el contenedor ajeno al proyecto conservaron sus datos y funcionamiento.

## Integración de auditoría P3

[SPEC-25](../spec-p3/spec_25_security_audit.md) y [ADR-028](../adr/ADR-028-security-logger-auditor.md)
incorporan eventos de seguridad de Core/VOD, suscripciones audit.core/audit.vod y un servicio
con almacenamiento propio. Las autorizaciones y auditorías de dominio existentes se conservan.
La evidencia se publica desde outbox; su consulta exige sesión administrativa vigente en Core.

## Perfil en nube P4

[ADR-039](../adr/ADR-039-despliegue-nube-ec2.md) distribuye la instalación integrada en siete instancias
EC2 creadas con Terraform (`infra/cloud`). El perfil local sigue siendo la referencia de un solo anfitrión.
Cada red de Compose se crea como red overlay de Swarm con el mismo aislamiento y direccionamiento. Así se
conservan los nombres de servicio, los certificados internos, las IP fijas del borde y la segmentación de CA-10.
`topology.json` define la ubicación. Los tres nodos de RabbitMQ, los dos Gateways y los dos SSR (primario
y reserva) quedan en instancias distintas.

El WAF publica la entrada del navegador (3445) y la móvil (3446) con un certificado de Let's Encrypt para
el nombre `sslip.io` de su IP elástica. El WAF sigue verificando los reverse proxies con la CA del proyecto.
Las IP elásticas se conservan cuando se quitan las instancias entre sesiones. Cada trabajador recibe solo
los archivos que montan sus servicios. La actualización del estado se hace en el lugar y conserva la
selección de SSR vigente.

La cuenta del curso admite como máximo ocho instancias de 2 vCPU. Las bases de datos, Streaming y el nodo
de entrada siguen siendo puntos únicos de falla. CA-11 a CA-13 se marcan con el commit de entrega y la
evidencia de ese despliegue. Las mediciones anteriores de la nube corresponden a `a72b751` y no lo sustituyen.

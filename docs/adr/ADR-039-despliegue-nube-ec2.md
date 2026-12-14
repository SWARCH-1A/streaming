# ADR-039 · Despliegue P4 en varias instancias EC2

- Estado de la decisión: propuesta para revisión del rol Nube.
- Alcance: SPEC-24 y escenarios de confiabilidad de P4. Perfil en nube para pruebas y sustentación.
- Base: perfil integrado de `infra/local/dev.py`, segmentación P3 ([ADR-030](ADR-030-segmentacion-red.md)),
  WAF ([ADR-031](ADR-031-waf-modsecurity-crs.md)), Cluster ([ADR-016](ADR-016-rabbitmq-eventos-p2.md)) y B3/B4.

## Contexto

El equipo decidió desplegar P4 en AWS y repartir los servicios entre varias instancias, en lugar de un solo
anfitrión. Toda la instalación es un único proyecto Docker Compose. Su CA emite certificados con los nombres
de servicio (`core`, `live`, `media-server`…), y la segmentación de P3 depende de las redes internas de Docker.

La cuenta del equipo está en el plan gratuito de AWS. Solo admite tipos elegibles para la capa gratuita
(el mayor es `m7i-flex.large`, con 2 vCPU y 8 GB) y tiene un cupo medido de 16 vCPU. Por eso caben, como
máximo, ocho instancias. Una instancia por contenedor (unas 33) requiere cambiar de plan y ampliar el cupo.

## Decisión

Terraform crea siete instancias `m7i-flex.large` con Ubuntu 24.04 en una zona de `us-east-2`. Las entradas
`edge` (WAF, 3445/TCP) y `media` (RTMPS, 11938/TCP) tienen IP elástica. Los nodos se comunican entre sí sin
restricción dentro de su grupo de seguridad. SSH solo se admite desde las direcciones de los operadores.

Docker Swarm se usa solo como plano de control de red. Cada red de Compose se crea como red overlay
*attachable* llamada `vault_<red>`, con el mismo `internal` y, donde el perfil local fija direcciones (API,
ingreso a Gateways y borde), con la misma subred. Cada servicio se inicia con `docker compose up --no-deps`
en el nodo que indica `topology.json`, con los mismos archivos de Compose más `compose.cloud.yaml`. Los
nombres de servicio, los certificados, las IP fijas y la pertenencia a redes no cambian.
Como un trabajador de Swarm solo resuelve una red overlay en la que ya tiene un contenedor, cada trabajador
mantiene un contenedor inactivo por red. Cada uno se une a una sola red y no conecta segmentos.

La ubicación separa en instancias distintas los tres nodos de RabbitMQ, los dos Gateways y los dos SSR
(primario y reserva). Comparten nodo los servicios que comparten volumen: `media-server` con
`media-recorder`, y `waf` con `waf-relay`. Cada base de datos queda en el nodo de su servicio propietario.

El WAF de `edge` sirve un certificado público (Let's Encrypt) para el nombre `sslip.io` de su IP elástica,
y sigue verificando a Caddy con la CA del proyecto. Las IP elásticas se conservan cuando se quitan los nodos
entre sesiones, así que el origen, el certificado y el destino de la aplicación móvil no cambian.

Cada nodo construye las imágenes de sus servicios desde el mismo commit, y `deploy.py` verifica que todos
estén en él. El estado privado se genera una vez en `edge`. Cada trabajador recibe solo lo que montan sus
servicios, sin la llave de la CA y sin credenciales ajenas. La actualización se hace en el lugar y conserva
la selección de SSR. No se guardan llaves de AWS en las instancias. La entrada móvil de
[ADR-040](ADR-040-entrada-por-cliente.md) (`proxy-mobile`, 3446) vive en `edge` junto a la del navegador.

## Consecuencias

- La caída de una instancia es un fallo real de nodo para Cluster, el balanceo entre Gateways y la reserva
  SSR. Ya no es solo la caída de un contenedor en el mismo anfitrión.
- `edge` concentra la entrada pública y el gestor de Swarm. Si cae, se pierde la entrada. Los contenedores
  de los demás nodos siguen en ejecución, pero no pueden unirse contenedores nuevos a las redes. Las bases
  de datos y Streaming siguen siendo puntos únicos de falla, como en el perfil local.
- El tráfico overlay no se cifra con IPsec. Los enlaces internos mantienen el TLS del perfil local.
  La segmentación debe repetirse sobre este despliegue antes de citarla como evidencia de P3.
- Las mediciones en nube se etiquetan con el commit y el entorno. Con 2 vCPU por nodo no se comparan en
  valores absolutos con las series en PC.
- Costo aproximado de 0,7 USD por hora encendido. Las instancias se detienen entre sesiones.

## Alternativas

- **Un solo anfitrión con todo el Compose:** conserva toda la evidencia, pero el equipo lo descartó porque
  no se diferencia de ejecutar en un PC.
- **Una instancia por contenedor:** bloqueada por el plan gratuito y el cupo de 16 vCPU. Se puede ampliar
  `topology.json` cuando cambien esos límites.
- **Kubernetes (EKS o k3s):** solo existen manifiestos para el pool de MediaMTX ([ADR-037](ADR-037-origenes-mediamtx.md)).
  Llevar el resto a Kubernetes no cabía en el plazo, y EKS cobra el plano de control aparte.

# ADR-033 · Balancear la entrada en dos API Gateways

- Estado: implementada en la rama A1 para revisión.
- Alcance: SPEC-16, SPEC-24 y RNF-011/014. Perfil integrado local.
- Referencia de P3: `c2d9de6`. El control de borde se apoya en ADR-023, ADR-030 y ADR-031. El relay de ADR-032 conserva su canal de evidencia.

## Contexto

En P3 Caddy enviaba Catálogo a Core y Explorar al Gateway. Replicar únicamente ese agregado habría dejado las páginas, el chat y los medios con otro recorrido. La corrección docente pide concentrar el enrutamiento funcional en el API Gateway y preservar las decisiones de seguridad en el borde.

## Decisión

El WAF inspecciona las solicitudes web y móviles, que entran por listeners distintos y cada una por su reverse proxy ([ADR-040](ADR-040-entrada-por-cliente.md)). Caddy valida el origen, rechaza las rutas reservadas, limpia las cabeceras de servicio y distribuye el tráfico con round robin. Comprueba cada dos segundos la salud del proceso en `/healthz`, con un segundo de espera. Cada destino presenta un certificado firmado por la CA local. El listener de salud permanece privado. Cuando un proveedor de dominio pierde disponibilidad, el contrato de la pantalla sigue determinando si devuelve una sección parcial o un error esencial.

Los dos Gateways ejecutan la misma imagen, con identificadores y hojas TLS propios. El Gateway entrega páginas a Web SSR, Catálogo a Core, chat a Chat, HLS al adaptador de Streaming y grabaciones a VOD. Compone Explorar con Discovery y VOD. Las decisiones de autorización siguen en cada dominio. OBS conserva la ingesta RTMPS de MediaMTX.

La red interna `gateway-ingress` solo une los reverse proxies (navegador y móvil) con las réplicas. Core reconoce las dos IP de las réplicas en la red API. SSR dispone del alias TLS `gateway-api` en la red interna `presentation` para las lecturas privadas. B4 puede sustituir la resolución por Consul. El ID de solicitud y la procedencia `edge` o `internal` permiten medir por separado ingreso público y lecturas SSR.

## Consecuencias

Se mantiene una variante de una réplica para comparar capacidad con la misma caché, el mismo WAF y los mismos datos. El balanceo protege las peticiones nuevas durante la retirada de una réplica. Una conexión WebSocket ya establecida puede requerir reconexión. Se conserva la semántica de comandos e idempotencia y se evita el reenvío deliberado de escrituras. El WAF, Caddy y los proveedores únicos siguen limitando disponibilidad y rendimiento. El protocolo y sus resultados se publican con el [kit A1–A2](../../labs/p4-a1/README.md).

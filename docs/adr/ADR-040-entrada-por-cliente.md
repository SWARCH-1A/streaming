# ADR-040 · Entrada por cliente: un WAF y un reverse proxy por tipo de cliente

- Estado de la decisión: propuesta para revisión (integración local).
- Alcance: SPEC-16, SPEC-24, SPEC-04 (`playbackUrl`) y SPEC-19. Perfil integrado de `infra/local/dev.py`.
- Base: segmentación ([ADR-030](ADR-030-segmentacion-red.md)), WAF ([ADR-031](ADR-031-waf-modsecurity-crs.md)),
  evidencia del WAF ([ADR-032](ADR-032-evidencia-waf-auditor.md)) y balanceo de Gateways
  ([ADR-033](ADR-033-balanceo-gateway.md)).

## Contexto

Navegador y móvil compartían un solo camino: WAF (3445) → Caddy → Gateway / Web. Un mismo proceso Caddy
atendía las páginas SSR y la API que consume la app, con la misma configuración, los mismos orígenes
admitidos y las mismas rutas. La app no usa páginas, administración ni salas de visualización conjunta,
pero la entrada las alcanzaba. Se pide que cada cliente tenga su propio reverse proxy hacia el API Gateway
sin abrir una puerta que se salte el WAF.

## Decisión

**Un WAF, dos entradas.** El contenedor `waf` publica dos listeners: 3445 → 8443 (navegador) y
3446 → 8444 (móvil). El listener que aceptó la conexión elige el reverse proxy (`map $server_port`
en `infra/waf/default.conf.template`). Ninguna cabecera de la petición puede elegirlo, y un listener sin
entrada asignada no tiene upstream vivo y responde 503. Ambas entradas pasan por el mismo ModSecurity y el
mismo CRS, y comparten el spool de auditoría, el relay y el Security Logger. Los límites de peticiones y de
conexiones por dirección se cuentan por entrada.

**Dos reverse proxies.**

| Servicio | Entrada | Configuración | Destinos |
| --- | --- | --- | --- |
| `proxy` | Navegador | `Caddyfile` | Gateways (agregados, APIs, WS, HLS) y, por el Gateway, Web SSR |
| `proxy-mobile` | Móvil | `Caddyfile.mobile` | Solo Gateways, y solo lo que usa la app: `/api/{identity,profile,channels,me,chat,notifications,vods,streams,screens}`, `/api/taxonomy`, `/api/discovery/graphql`, `/hls`, `/vod-media` y `/realtime/chat/sessions` |

`proxy-mobile` responde 404 a las páginas y a todo lo demás (`/api/admin`, `/api/watch-parties`,
`/internal`, salud y métricas). Redirige los alias de host a su propio origen y nunca al del navegador.
Ninguno publica puertos. Ambos viven en `edge`, con IP fija, y en `gateway-ingress`. Solo el WAF puede
declarar la dirección del cliente. Los Gateways confían exactamente en las dos IP de `gateway-ingress`
(`GATEWAY_TRUSTED_PROXIES`). `proxy-mobile` no pertenece a `presentation`, así que no alcanza a Web SSR
por red. El servicio `proxy` conserva su nombre para no cambiar laboratorios y pruebas existentes.

**Origen de los enlaces de video.** Streaming construía `playbackUrl` con el origen del navegador
(`STREAMING_PUBLIC_HLS_BASE_URL=${WEB_ORIGIN}`). Un móvil que entrara por 3446 habría recibido enlaces a
3445, y la app rechaza un origen distinto del suyo. `STREAMING_PUBLIC_HLS_BASE_URL=/` hace que
`playbackUrl` sea la ruta `/hls/{sessionId}/index.m3u8`, y cada cliente la resuelve contra el origen por
el que entró. El contrato ya admitía esa forma (Core valida `playbackUrl` absoluta o ruta `/hls`; las
`previewUri` ya son rutas del mismo origen) y la app móvil acepta rutas que empiezan por `/`. Con `/` el
servicio acepta también la forma de producción sin exigir HTTPS absoluto.

**Resto de orígenes.** `WEB_ORIGIN` sigue siendo el origen del navegador en Core (CORS y recuperación de
cuenta), Chat, Streaming, VOD, Notificaciones y la retirada de contenido del Gateway. Esas validaciones
protegen cookies y CSRF de navegador. El cliente nativo no envía cookie ni `Origin` y se autentica con
Bearer, así que no depende de ellas.

**Estado y compatibilidad.** `init` conserva los secretos y añade `P1_MOBILE_HTTPS_PORT` (3446),
`MOBILE_ORIGIN` y las IP `LOCAL_EDGE_MOBILE_PROXY_IP` (edge + 4) y `LOCAL_INGRESS_MOBILE_PROXY_IP`
(ingreso + 3). Una instalación existente las deriva sin intervención. `lan` mueve el origen móvil junto con
el del navegador. El respaldo incluye `Caddyfile.mobile`; al restaurar una copia anterior se genera y se
elige un puerto libre para su entrada móvil. Ambos proxies presentan el certificado de entrada
(`web.crt`, SAN `proxy`), y el WAF verifica ese nombre para los dos.

## Opciones y consecuencias

- **Un WAF por cliente.** Aislaría límites y colas por completo. Duplica ModSecurity, el spool, el relay y las
  reglas, y permite que las dos políticas diverjan. Ambos clientes tienen hoy la misma política, así que se
  elige el WAF compartido, que además conserva una sola cadena de evidencia (ADR-032).
- **Un solo Caddy con rutas por puerto.** No separa proceso, configuración ni superficie, que es lo pedido.
- **Redes de borde e ingreso por cliente.** Los dos proxies deben alcanzar los mismos Gateways en
  `gateway-ingress`, así que por red se alcanzan entre sí. Duplicar subredes no cambia esa pertenencia.
  La separación entre clientes es de proceso, configuración y rutas admitidas, no de red.
- **Enlaces absolutos por entrada.** Exigiría que Streaming, VOD y el Gateway supieran por qué entrada llegó
  cada petición. La ruta relativa elimina esa dependencia.

Consecuencias:

- El WAF es un punto único de falla de ambas entradas y comparte su CPU. Comprometerlo alcanza a ambos proxies.
- `playbackUrl` deja de ser absoluta. Un consumidor que la necesite absoluta debe resolverla contra su origen.
- Una app compilada con el puerto 3445 sigue funcionando por la entrada del navegador, pero sin la separación.
  La app debe compilarse con `-PvaultOrigin=https://host:3446`.
- Las pruebas de WAF, segmentación y reproducción se repiten sobre las dos entradas. Los despliegues que
  enumeran servicios o puertos por nodo (por ejemplo en la nube) deben añadir `proxy-mobile` y el puerto 3446.

# Gateway de agregación

El Gateway Go es el punto de enrutamiento y agregación del perfil integrado. Caddy distribuye
las peticiones admitidas por el WAF entre las réplicas saludables. Cada Gateway entrega páginas a
SSR, enruta las APIs de dominio y retransmite WebSocket y medios. La tabla recoge las operaciones
que resuelve con lógica propia. [SPEC-16](../../docs/spec-p2/spec_16_gateway.md) ·
[Despliegue y medición para A2](../../labs/p4-a1/README.md).

| Ruta | Contrato | Esencial | Secciones |
| --- | --- | --- | --- |
| `GET /api/screens/channels/{handle}` | `P2ChannelScreen` | canal (Core) | live, vods, follow |
| `GET /api/screens/watch/{streamId}` | `P2WatchScreen` | emisión y sesión (Streaming) | canal, rendiciones |
| `GET /api/screens/vods/{vodId}` | `P2VodScreen` | VOD y mapping | canal |
| `GET /api/screens/explore` | `P2ExploreScreen` | — | vods, discovery |
| `POST /api/admin/content-removals` | `p2.admin.content-removal` | — | reenvío único a VOD |

En Explorar, la lectura de VOD pasa por un Circuit Breaker por réplica
([ADR-038](../../docs/adr/ADR-038-circuit-breaker-vod-explorar.md)): tras 5 fallos elegibles
consecutivos (5xx, cuerpo inválido, conexión rechazada o 504) deja de llamar a VOD durante 15 s y
responde la parte de Discovery con `meta.partial=true`; después deja pasar una sola sonda. Los 4xx
no cuentan. Los cambios de estado se registran como `circuit_state` con `instance` y `requestId`.

Las consultas independientes son concurrentes, con presupuesto total de 3s (504 al agotarse) y
cancelación de las lecturas internas. Cuerpos internos acotados a 2MiB; respuestas `no-store, private`.
Hacia Core/VOD solo se copian `stream_session` y Authorization; Streaming y Discovery no reciben
identidad. En watch, una credencial presentada se valida con `GET /api/profile/me` (401 si Core la
rechaza), porque sus demás lecturas son públicas. Ningún header `X-Service-*`, `X-Session-Credential` ni `Forwarded` del cliente se reenvía.

Variables: `GATEWAY_CORE_URL`, `GATEWAY_VOD_URL`, `GATEWAY_STREAMING_URL` (upstreams privados),
`GATEWAY_TRUSTED_PROXIES` (IP/CIDR separados por coma cuyo X-Forwarded-For se acepta; en local, las
IP fijas de los dos reverse proxies Caddy, navegador y móvil), `GATEWAY_TLS_CERT_FILE`, `GATEWAY_TLS_KEY_FILE`, `SSL_CERT_FILE`,
`GATEWAY_PUBLIC_ORIGIN`, `GATEWAY_VOD_TOKEN`, `GATEWAY_VOD_INTERNAL_URL`,
`GATEWAY_VOD_BREAKER_FAILURES` (5) y `GATEWAY_VOD_BREAKER_OPEN` (`15s`). La imagen copia las
consultas GraphQL generadas; `GATEWAY_QUERIES_FILE` permite otra ubicación de ese mismo artefacto.
Core reconoce las dos IP fijas de la red API (`LOCAL_GATEWAY_IP` y `LOCAL_GATEWAY_2_IP`). Los
permisos pertenecen a los servicios. No reenviar secretos de servicio desde clientes.

```sh
cd services/gateway
go vet ./... && go test -count=1 -race ./...
# Validar las respuestas producidas por las pruebas contra contracts/p2.json:
GATEWAY_SCREEN_SAMPLES=/tmp/screens go test -count=1 ./...
for f in /tmp/screens/*.json; do (cd ../../contracts && python check_p2.py --public --payload "$(basename "$f" | cut -d. -f1)" "$f"); done
```

Borde y stack: `python tests/integration/p2-gateway-edge/run.py` (Caddyfile real, solo Docker) y
`python3 tests/integration/p2-gateway/run.py` con el stack local levantado. La adopción del agregado
watch por SSR/móvil, la carga sostenida y las retiradas no VOD siguen pendientes (SPEC-16 §10).

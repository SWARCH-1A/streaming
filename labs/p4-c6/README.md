# C6 · Circuit Breaker hacia VOD e interoperabilidad con OBS

Dos escenarios de P4. El primero es de confiabilidad: cada Gateway deja de llamar a VOD cuando
VOD falla y Explorar sigue respondiendo con Discovery. El segundo es de interoperabilidad: una
emisión real desde OBS llega por RTMPS a MediaMTX y se reproduce en HLS desde otra sesión.
[ADR-038](../../docs/adr/ADR-038-circuit-breaker-vod-explorar.md) ·
[ADR-037](../../docs/adr/ADR-037-origenes-mediamtx.md) (orígenes MediaMTX de C5).

## Componentes

| Elemento | Archivo | Función |
| --- | --- | --- |
| Circuit Breaker | `services/gateway/breaker.go` | Máquina de estados por réplica, clasificación de fallos y eventos JSON. |
| Uso en Explorar | `services/gateway/screens.go` (`exploreScreen`) | Consulta el circuito antes de llamar a VOD y le informa el resultado. |
| Configuración | `compose.yaml` (`GATEWAY_VOD_BREAKER_FAILURES`, `GATEWAY_VOD_BREAKER_OPEN`) | 5 fallos y 15 s por defecto en `gateway` y `gateway-2`. |
| Pruebas | `services/gateway/breaker_test.go` | Umbral, una sola sonda con 20 visitas simultáneas, 4xx, tiempo agotado, resultados tardíos de otra generación y contrato. |
| Ensayo aislado | `aislado/` | Imagen real del Gateway (dos réplicas detrás de Caddy) con VOD y Core de prueba. |
| Medición | `breaker.py` | Inyecta la falla, mantiene el tráfico, restaura VOD y arma la línea de tiempo de cada réplica. |
| OBS | `obs_watch.py` | Mide de "Iniciar transmisión" al primer segmento HLS y del cierre a la salida del estado reproducible. |

## Escenario de confiabilidad · Circuit Breaker

| Campo | Valor |
| --- | --- |
| Fuente | El servicio VOD, que deja de responder o rechaza conexiones. |
| Estímulo | Lecturas de Explorar que fallan por 5xx, conexión rechazada o agotamiento de los 3 s. |
| Artefacto | La lectura de VOD del agregado Explorar en cada réplica del API Gateway. |
| Entorno | Operación normal con dos Gateways detrás de Caddy y tráfico continuo de visitantes. |
| Respuesta | Tras 5 fallos consecutivos la réplica abre el circuito, deja de llamar a VOD y responde Explorar parcial con Discovery. A los 15 s deja pasar una sola sonda y, si VOD responde, vuelve a la pantalla completa. |
| Medida de la respuesta | Cero llamadas ordinarias a VOD con el circuito abierto, 100 % de respuestas 200 con `meta.partial=true` y Discovery disponible, una sonda por intervalo, latencia abierta ≤ 50 ms y regreso a la pantalla completa ≤ 15 s después de restaurar VOD. |

### Ejecutar

Ensayo aislado (Windows con Docker Desktop, Linux o WSL; no necesita el stack completo):

```sh
docker compose -p vaulttv-c6 -f labs/p4-c6/aislado/compose.yaml up -d --build --wait
python3 labs/p4-c6/breaker.py --isolated                # VOD congelado (docker pause)
python3 labs/p4-c6/breaker.py --isolated --fault stop   # VOD detenido
docker compose -p vaulttv-c6 -f labs/p4-c6/aislado/compose.yaml down
```

Stack integrado (WSL, con `python3 infra/local/dev.py up` ya en marcha): el mismo comando sin
`--isolated`. Las lecturas entran por la entrada pública (WAF → Caddy → Gateway). Cada respuesta
se atribuye a su réplica con el `requestId` que registra el Gateway en `gateway_request`. El
programa restaura VOD aunque la ejecución falle. La evidencia queda en
`test-results/p4-c6/<corrida>/`: `raw.json` (registros filtrados, no se versiona), `evidence.json`
y `timeline.md`. Para volver a analizar una corrida: `python3 labs/p4-c6/breaker.py --analyze <corrida>/raw.json`.

La pertenencia de una visita al intervalo abierto se decide con la hora de llegada que registra
el propio Gateway, que usa el mismo reloj que sus eventos del circuito. El reloj del cliente
(Windows o WSL) puede diferir en decenas de milisegundos del de la máquina virtual de Docker.

### Resultados del ensayo aislado (13-dic-2026)

Imagen del Gateway compilada desde la rama `p4/c6`, con la corrección de generaciones de la
revisión del PR #60. Umbral de 5 fallos, 15 s abierto, 4 visitas por segundo durante la falla y
20 lecturas secuenciales antes y después.

| Medida | VOD congelado · `gateway` | VOD congelado · `gateway-2` | VOD detenido · `gateway` | VOD detenido · `gateway-2` |
| --- | --- | --- | --- | --- |
| Visitas atendidas | 83 | 83 | 89 | 90 |
| Visitas con el circuito abierto | 44 | 45 | 54 | 53 |
| Llamadas ordinarias a VOD con el circuito abierto (Gateway / VOD) | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Respuestas abiertas 200, parciales y con Discovery | 100 % | 100 % | 100 % | 100 % |
| Aperturas · sondas | 2 · 2 | 2 · 2 | 2 · 2 | 2 · 2 |
| Mediana sana · fallando · abierta (ms) | 46 · 2960 · 8 | 7 · 2958 · 9 | 6 · 2477 · 6 | 49 · 3007 · 6 |
| De la falla a la apertura | 5,5 s | 5,2 s | 5,7 s | 6,5 s |
| De VOD sano al circuito cerrado | 8,0 s | 9,9 s | 5,7 s | 5,9 s |

En cada réplica: la apertura ocurrió con exactamente 5 fallos consecutivos. La primera sonda
llegó con VOD todavía caído, falló por tiempo agotado (504) y volvió a abrir el circuito. La
segunda llegó con VOD sano y lo cerró. Las siguientes visitas fueron completas. Con VOD detenido,
las lecturas fallidas tardaron entre 2,5 y 3 s. Al reanudar VOD después de la pausa, VOD procesó
6 lecturas que el Gateway había abandonado antes de abrir el circuito. Se enviaron antes de la
apertura y no cuentan como llamadas con el circuito abierto. Detalle por evento en
[`resultados/aislado-pausa/timeline.md`](resultados/aislado-pausa/timeline.md) y
[`resultados/aislado-detenido/timeline.md`](resultados/aislado-detenido/timeline.md).

La corrida en el stack integrado con el candidato de Nube queda pendiente.

### Cómo reconocer una respuesta parcial (para k6 y las demás pruebas)

Con el circuito abierto, `GET /api/screens/explore` responde **200** (no 503) con:

```json
{"vods": {"status": "UNAVAILABLE", "error": {"code": "VOD_UNAVAILABLE", "retryable": true, "requestId": "..."}},
 "discovery": {"status": "AVAILABLE", "data": {...}},
 "meta": {"partial": true, "requestId": "..."}}
```

Un `check` de k6 que solo mire el código 200 la cuenta como éxito. Para separarlas, revisar
`meta.partial`. En una prueba de rendimiento con VOD sano, `meta.partial=true` indica que VOD
falló y que el circuito pudo abrirse. En los registros del Gateway aparece `circuit_state`.

## Escenario de interoperabilidad · OBS → RTMPS → MediaMTX → HLS

| Campo | Valor |
| --- | --- |
| Fuente | Un creador con OBS Studio, un programa de emisión externo al sistema. |
| Estímulo | Inicia una transmisión con el servidor y la clave que muestra el Estudio de emisión. |
| Artefacto | La ingesta RTMPS de MediaMTX (en el perfil de C5, detrás de HAProxy) y la entrega HLS por la entrada pública. |
| Entorno | Operación normal; el espectador está en otra sesión del navegador, sin la cuenta del creador. |
| Respuesta | El sistema acepta el flujo con TLS, autoriza la clave, lo publica como sesión y el espectador lo reproduce en HLS. Al detener OBS, la emisión deja de estar reproducible. |
| Medida de la respuesta | Tiempo de "Iniciar transmisión" al primer segmento HLS descargado y a la imagen visible, en 2 rondas; el `sessionId` de cada ronda se correlaciona con los registros de Live y Media. |

### Ejecutar (con OBS, la persona de C6)

1. Con Nube, acordar la dirección RTMPS real del candidato. En local es
   `rtmps://localhost:11938/live`; el Estudio muestra el valor exacto.
   OBS valida el certificado del receptor y por defecto no confía en la CA del ensayo. Confiar
   en ella solo durante la prueba (Windows, PowerShell, usuario actual) y retirarla al terminar:
   ```powershell
   $ca = Import-Certificate -FilePath <estado>\ca.crt -CertStoreLocation Cert:\CurrentUser\Root
   # ... prueba con OBS (reiniciar OBS después de importar) ...
   Remove-Item "Cert:\CurrentUser\Root\$($ca.Thumbprint)"
   ```
   No desactivar la verificación TLS en OBS. `ca.crt` no se publica ni se adjunta a la evidencia.
2. Entrar con la cuenta del creador a `/studio` → "Credenciales de emisión". Copiar
   "Servidor" y "Clave de retransmisión" en OBS (Ajustes → Emisión → Servicio personalizado).
   La clave solo se muestra una vez.
3. En OBS, armar una escena reconocible: un reloj o cronómetro en pantalla y audio
   (micrófono o un tono).
4. Abrir la emisión en otra ventana privada del navegador (sin sesión) en `/watch/<streamId>`.
5. En WSL, desde el checkout del commit final del PR y sin cambios locales:
   `python3 labs/p4-c6/obs_watch.py <streamId o dirección /watch/...> --rounds 2`.
   Seguir las indicaciones: Enter al iniciar en OBS, Enter al ver la imagen y Enter al detener.
   Entre rondas, detener OBS, esperar más de 30 s y volver a emitir: cada ronda debe tener un
   `sessionId` distinto. Al detener OBS la sesión pasa a gracia de reconexión
   (`RECONNECT_GRACE`, 30 s en `services/streaming/src/domain/session.rs`); si OBS vuelve a
   emitir dentro de ese plazo, Live reanuda la misma sesión y el programa aborta la ronda.
   El programa falla de forma explícita si se vence el plazo (`--timeout`, 180 s) sin sesión,
   sin segmento HLS, sin confirmación del espectador o sin que la emisión deje de ser reproducible.
6. Guardar una captura de OBS y del reproductor lado a lado, sin la ventana de ajustes de
   emisión ni la clave visible.

El resultado queda en `test-results/p4-c6/<fecha>-obs/obs.json`, con los `sessionId`, los
tiempos y el SHA del checkout (`commit.dirty=true` si había cambios sin commit). La grabación
y el VOD se registran aparte, solo si se validaron.

### Recorrido

- **Ingesta:** OBS → RTMPS (`media-server:1936`, publicado en loopback; en el perfil de C5,
  HAProxy delante del grupo de MediaMTX) → MediaMTX. MediaMTX consulta cada publicación al
  adaptador Media (`live:8090/internal/media/auth`), que la autoriza ante Streaming
  (`/internal/streaming/ingest/authorize`) y registra la fuente de la sesión.
- **Reproducción:** espectador → WAF → Caddy → Gateway (pantalla `/api/screens/watch/{streamId}`
  y ruta `hls`) → adaptador Media (`live:8888`, `/hls/<sessionId>/…`) → MediaMTX
  (`media-server:8888`). El adaptador traduce el `sessionId` público a la ruta interna de la
  ingesta, entrega solo sesiones `LIVE` y `PLAYABLE` y se presenta ante MediaMTX con el secreto
  HLS; el navegador nunca conoce la ruta de la clave.

### Tácticas y patrones

Lectura del diseño a partir del código; el equipo la confirma para la entrega.

| Táctica (gestionar interfaces) | Dónde se aplica |
| --- | --- |
| Adaptar la interfaz (*tailor interface*) | El adaptador Media (`services/streaming/src/media_adapter/`) convierte el callback HTTP de MediaMTX en el contrato de autorización de Streaming y expone el HLS de MediaMTX bajo `/hls/<sessionId>/…`, con la verificación de estado de la sesión. |
| Orquestar | El Gateway compone la pantalla `watch` (Live y demás dominios) y le entrega al espectador la sesión y el `masterPlaylistUri`; el adaptador encadena MediaMTX → Streaming en la autorización de la ingesta. |
| Protocolos y formatos estándar | RTMPS para la ingesta (RF-017), HLS con fMP4 para la reproducción (RF-024) y HTTP con JSON entre componentes, sin bibliotecas compartidas entre lenguajes (RNF-046, RNF-047). |

| Patrón | Elemento |
| --- | --- |
| Adapter | Adaptador Media entre MediaMTX y Streaming. |
| API Gateway | Gateway: pantalla `watch` y ruta `hls` como única entrada del espectador detrás del WAF y Caddy. |

### Resultados

**Candidato `a72b751` (14-dic-2026, UTC).** Stack aislado con `labs/p4-a1/k6-lan/servidor.py`
(dos Gateways y Service Discovery), OBS Studio en Windows con x264 a 1280×720 y 30 fps, y Edge
InPrivate como espectador. `obs_watch.py` desde un checkout limpio de `a72b751`.

| Ronda | `sessionId` | Reproducible | Primer segmento HLS | Imagen vista | Deja de ser reproducible tras detener |
| --- | --- | --- | --- | --- | --- |
| 1 | `ses_01a272e0-3f94-7651-8bb6-c0530acb1e1a` | 35,8 s | 37,1 s (626 094 B, `video/mp4`) | 52,2 s | 0,14 s |

La ronda 2 empezó dentro de la gracia de reconexión y Live reanudó la misma sesión, así que el
programa abortó sin escribir `obs.json`. Los valores de la ronda 1 se tomaron de la salida del
programa. Captura del espectador: [`resultados/obs-a72b751/reproductor-ronda1.png`](resultados/obs-a72b751/reproductor-ronda1.png).

**Ensayo previo en `6c005dc` (13-dic-2026).** Dos rondas completas con sesiones distintas, con
un arnés que controlaba OBS y un Chrome aislado, no con `obs_watch.py`:
[`resultados/obs-6c005dc/obs.json`](resultados/obs-6c005dc/obs.json).

| Ronda | `sessionId` | Reproducible | Primer segmento HLS | Reproducción decodificada | Fin de sesión tras detener |
| --- | --- | --- | --- | --- | --- |
| 1 | `ses_01a270fc-22ee-77cb-93a2-64e1c971bec1` | 62,8 s | 66,8 s | 80,4 s | 32,0 s |
| 2 | `ses_01a270fd-6b03-747e-ae20-31d7a94ab4ca` | 24,2 s | 30,6 s | 44,7 s | 31,1 s |

Entre `6c005dc` y `a72b751` solo cambian el circuito del Gateway hacia VOD, `obs_watch.py`,
los resultados del ensayo aislado y documentación; ningún archivo del recorrido de ingesta y
HLS. Pendiente: dos rondas con `obs.json` en el mismo candidato.

## Transferencia

- **Persona 3:** PR de `p4/c6` con pruebas, las dos variables y su valor por defecto, y el
  estado sano después del ensayo: el programa restaura VOD y espera su chequeo de salud.
- **Nube:** dirección RTMPS del candidato y configuración del receptor para la prueba con OBS.
- **Persona 4:** la sección "Cómo reconocer una respuesta parcial".
- **Persona 5:** las dos fichas, las líneas de tiempo por Gateway de `resultados/`, la evidencia
  de OBS y el recorrido C&C de la sección "Recorrido": OBS → RTMPS → (HAProxy en el perfil de
  C5) → MediaMTX → adaptador Media → Streaming, y espectador → WAF → Caddy → Gateway (ruta
  `hls`) → adaptador Media (`live:8888`) → MediaMTX.
- **C5:** los eventos del circuito no generan auditoría. Las 5 denegaciones de VOD
  ↔ 5 eventos visibles para ADMIN se correlacionan por `requestId` en la regresión de seguridad.

Límites por réplica: cada Gateway cuenta sus propios fallos y abre por su cuenta. Con dos
réplicas y Caddy repartiendo, el sistema necesita unas 10 visitas fallidas para que ambos abran.

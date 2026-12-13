# Circuit Breaker VOD · stop

Umbral 5 fallos, abierto 15s.

| Marca | Hora (UTC) |
| --- | --- |
| start | 2026-12-13T20:57:11.662+00:00 |
| fault | 2026-12-13T20:57:12.214+00:00 |
| restore | 2026-12-13T20:57:44.493+00:00 |
| restored | 2026-12-13T20:57:46.028+00:00 |
| end | 2026-12-13T20:57:53.666+00:00 |

## gateway

| Comprobación | Resultado |
| --- | --- |
| baselineComplete | sí |
| opensAtThreshold | sí |
| zeroOrdinaryVodCallsWhileOpen | sí |
| partialWhileOpenWithDiscovery | sí |
| oneProbePerHalfOpen | sí |
| returnsToComplete | sí |
| vodReceivedNothingWhileOpen | sí |

Peticiones: 89 · con el circuito abierto: 54 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 6, fallando 2477, cortocircuitada 6.
Del fallo a la apertura: 5742 ms · de la restauración al cierre: 5652 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T20:57:16.970450589Z | circuit_failure | status=504 consecutiveFailures=1 | c6_2c2c577954e5400d86597cb8 |
| 2026-12-13T20:57:17.469750969Z | circuit_failure | status=504 consecutiveFailures=2 | c6_5a4950dd40ce410bbf4cd57a |
| 2026-12-13T20:57:17.956416075Z | circuit_failure | status=503 consecutiveFailures=3 | c6_4c52d5feaa474ded95080ce8 |
| 2026-12-13T20:57:17.956479641Z | circuit_failure | status=503 consecutiveFailures=4 | c6_a504a18aa8ef482db2409d7c |
| 2026-12-13T20:57:17.956640986Z | circuit_failure | status=503 consecutiveFailures=5 | c6_831f30df439d45378af0b753 |
| 2026-12-13T20:57:17.956656135Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_831f30df439d45378af0b753 |
| 2026-12-13T20:57:33.380857749Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_f7aeb4945edd4158b499e338 |
| 2026-12-13T20:57:33.380934973Z | circuit_probe |  | c6_f7aeb4945edd4158b499e338 |
| 2026-12-13T20:57:36.379343903Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_f7aeb4945edd4158b499e338 |
| 2026-12-13T20:57:51.677924395Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_b02b33ab7e2b4f2b808e278c |
| 2026-12-13T20:57:51.677956398Z | circuit_probe |  | c6_b02b33ab7e2b4f2b808e278c |
| 2026-12-13T20:57:51.680177103Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_b02b33ab7e2b4f2b808e278c |

## gateway-2

| Comprobación | Resultado |
| --- | --- |
| baselineComplete | sí |
| opensAtThreshold | sí |
| zeroOrdinaryVodCallsWhileOpen | sí |
| partialWhileOpenWithDiscovery | sí |
| oneProbePerHalfOpen | sí |
| returnsToComplete | sí |
| vodReceivedNothingWhileOpen | sí |

Peticiones: 90 · con el circuito abierto: 53 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 49, fallando 3007, cortocircuitada 6.
Del fallo a la apertura: 6522 ms · de la restauración al cierre: 5908 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T20:57:16.727476895Z | circuit_failure | status=504 consecutiveFailures=1 | c6_56f495c65a07423abd789e8e |
| 2026-12-13T20:57:17.219189561Z | circuit_failure | status=504 consecutiveFailures=2 | c6_da265f7a86bd4d2ca8b50877 |
| 2026-12-13T20:57:17.721157518Z | circuit_failure | status=504 consecutiveFailures=3 | c6_40fa4ea5a4544a6083e63668 |
| 2026-12-13T20:57:18.227567039Z | circuit_failure | status=504 consecutiveFailures=4 | c6_0769e879db0a447f92fdc884 |
| 2026-12-13T20:57:18.73601996Z | circuit_failure | status=504 consecutiveFailures=5 | c6_70f276a4008f422ebe3310d4 |
| 2026-12-13T20:57:18.736097806Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_70f276a4008f422ebe3310d4 |
| 2026-12-13T20:57:34.104364646Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_c1d66016c83c435881153e53 |
| 2026-12-13T20:57:34.104409692Z | circuit_probe |  | c6_c1d66016c83c435881153e53 |
| 2026-12-13T20:57:37.106359614Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_c1d66016c83c435881153e53 |
| 2026-12-13T20:57:51.934633712Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_f942929707c5447799faf93a |
| 2026-12-13T20:57:51.934674571Z | circuit_probe |  | c6_f942929707c5447799faf93a |
| 2026-12-13T20:57:51.936857584Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_f942929707c5447799faf93a |

Resultado global: APROBADO

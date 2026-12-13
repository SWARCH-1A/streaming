# Circuit Breaker VOD · pause

Umbral 5 fallos, abierto 15s.

| Marca | Hora (UTC) |
| --- | --- |
| start | 2026-12-13T18:05:53.568+00:00 |
| fault | 2026-12-13T18:05:54.414+00:00 |
| restore | 2026-12-13T18:06:25.167+00:00 |
| restored | 2026-12-13T18:06:26.430+00:00 |
| end | 2026-12-13T18:06:36.197+00:00 |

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

Peticiones: 95 · con el circuito abierto: 55 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 50, fallando 2986, cortocircuitada 10.
Del fallo a la apertura: 5173 ms · de la restauración al cierre: 6295 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T18:05:57.545502832Z | circuit_failure | status=504 consecutiveFailures=1 | c6_80ec82164fc344fb9ba744a6 |
| 2026-12-13T18:05:58.051871928Z | circuit_failure | status=504 consecutiveFailures=2 | c6_a37e0b938aa3418687619b21 |
| 2026-12-13T18:05:58.55899014Z | circuit_failure | status=504 consecutiveFailures=3 | c6_b998b9cc8c0340509a9540e5 |
| 2026-12-13T18:05:59.075186253Z | circuit_failure | status=504 consecutiveFailures=4 | c6_8e7f194e32b74b1395558026 |
| 2026-12-13T18:05:59.587516874Z | circuit_failure | status=504 consecutiveFailures=5 | c6_7f2131639d5745f7b6d6ca08 |
| 2026-12-13T18:05:59.587557802Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_7f2131639d5745f7b6d6ca08 |
| 2026-12-13T18:06:14.604632194Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_b45cc5e087d3425b929ed06b |
| 2026-12-13T18:06:14.604775719Z | circuit_probe |  | c6_b45cc5e087d3425b929ed06b |
| 2026-12-13T18:06:17.605097128Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_b45cc5e087d3425b929ed06b |
| 2026-12-13T18:06:32.723150577Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_c186f02a02ce474b9aba9f1e |
| 2026-12-13T18:06:32.72326742Z | circuit_probe |  | c6_c186f02a02ce474b9aba9f1e |
| 2026-12-13T18:06:32.725394975Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_c186f02a02ce474b9aba9f1e |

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

Peticiones: 95 · con el circuito abierto: 54 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 12, fallando 2987, cortocircuitada 9.
Del fallo a la apertura: 5408 ms · de la restauración al cierre: 7026 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T18:05:57.799574068Z | circuit_failure | status=504 consecutiveFailures=1 | c6_21616700751546b188133a3a |
| 2026-12-13T18:05:58.339672478Z | circuit_failure | status=504 consecutiveFailures=2 | c6_d7347898a80340ea8446a962 |
| 2026-12-13T18:05:58.81254086Z | circuit_failure | status=504 consecutiveFailures=3 | c6_19944748067c4a1e982125f3 |
| 2026-12-13T18:05:59.322058017Z | circuit_failure | status=504 consecutiveFailures=4 | c6_7bc8e97ef43c431e9cd14e85 |
| 2026-12-13T18:05:59.82209621Z | circuit_failure | status=504 consecutiveFailures=5 | c6_29e41a09cd424736b14c79fc |
| 2026-12-13T18:05:59.822184682Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_29e41a09cd424736b14c79fc |
| 2026-12-13T18:06:14.855594534Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_ec24ab55e1ab44dda69e35d8 |
| 2026-12-13T18:06:14.855656904Z | circuit_probe |  | c6_ec24ab55e1ab44dda69e35d8 |
| 2026-12-13T18:06:17.85653307Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_ec24ab55e1ab44dda69e35d8 |
| 2026-12-13T18:06:33.455604225Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_438b531243a848fe8af7a64c |
| 2026-12-13T18:06:33.455633997Z | circuit_probe |  | c6_438b531243a848fe8af7a64c |
| 2026-12-13T18:06:33.456292583Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_438b531243a848fe8af7a64c |

Resultado global: APROBADO

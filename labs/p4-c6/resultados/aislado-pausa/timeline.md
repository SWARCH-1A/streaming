# Circuit Breaker VOD · pause

Umbral 5 fallos, abierto 15s.

| Marca | Hora (UTC) |
| --- | --- |
| start | 2026-12-13T20:56:22.581+00:00 |
| fault | 2026-12-13T20:56:23.177+00:00 |
| restore | 2026-12-13T20:56:53.982+00:00 |
| restored | 2026-12-13T20:56:55.495+00:00 |
| end | 2026-12-13T20:57:07.352+00:00 |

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

Peticiones: 83 · con el circuito abierto: 44 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 46, fallando 2960, cortocircuitada 8.
Del fallo a la apertura: 5459 ms · de la restauración al cierre: 7970 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T20:56:26.576900374Z | circuit_failure | status=504 consecutiveFailures=1 | c6_b45503875b9244a18d7d357f |
| 2026-12-13T20:56:27.087818055Z | circuit_failure | status=504 consecutiveFailures=2 | c6_ccbe64fabcd74640a8739286 |
| 2026-12-13T20:56:27.600534475Z | circuit_failure | status=504 consecutiveFailures=3 | c6_c0cda49b6bb74649a0533877 |
| 2026-12-13T20:56:28.118758207Z | circuit_failure | status=504 consecutiveFailures=4 | c6_94d91a65c77544f2a4d67128 |
| 2026-12-13T20:56:28.636283129Z | circuit_failure | status=504 consecutiveFailures=5 | c6_ceb7c69709fc4cb48a9edfc5 |
| 2026-12-13T20:56:28.636322278Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_ceb7c69709fc4cb48a9edfc5 |
| 2026-12-13T20:56:43.733306684Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_1f1e766d80df4843ac2e1cf1 |
| 2026-12-13T20:56:43.733348305Z | circuit_probe |  | c6_1f1e766d80df4843ac2e1cf1 |
| 2026-12-13T20:56:46.734107614Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_1f1e766d80df4843ac2e1cf1 |
| 2026-12-13T20:57:03.461285834Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_eed351918e92406fae8bafc4 |
| 2026-12-13T20:57:03.461330966Z | circuit_probe |  | c6_eed351918e92406fae8bafc4 |
| 2026-12-13T20:57:03.465466934Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_eed351918e92406fae8bafc4 |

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

Peticiones: 83 · con el circuito abierto: 45 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 7, fallando 2958, cortocircuitada 9.
Del fallo a la apertura: 5193 ms · de la restauración al cierre: 9877 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T20:56:26.324370121Z | circuit_failure | status=504 consecutiveFailures=1 | c6_d5df9b59a3dd4c87838c3831 |
| 2026-12-13T20:56:26.83187208Z | circuit_failure | status=504 consecutiveFailures=2 | c6_6888d0a06922426bbabe4460 |
| 2026-12-13T20:56:27.343265664Z | circuit_failure | status=504 consecutiveFailures=3 | c6_c151026fe13a4f7c81f3c50f |
| 2026-12-13T20:56:27.854799018Z | circuit_failure | status=504 consecutiveFailures=4 | c6_8a524b7ceb1d416da74d8fa8 |
| 2026-12-13T20:56:28.369605257Z | circuit_failure | status=504 consecutiveFailures=5 | c6_154266a7d91b45d091c9acaa |
| 2026-12-13T20:56:28.369653381Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_154266a7d91b45d091c9acaa |
| 2026-12-13T20:56:43.486661852Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_e93c236289da4c31825299bc |
| 2026-12-13T20:56:43.486695174Z | circuit_probe |  | c6_e93c236289da4c31825299bc |
| 2026-12-13T20:56:46.486962282Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_e93c236289da4c31825299bc |
| 2026-12-13T20:57:05.372141534Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_6737a8da5c1c4d7a85d69b25 |
| 2026-12-13T20:57:05.37218369Z | circuit_probe |  | c6_6737a8da5c1c4d7a85d69b25 |
| 2026-12-13T20:57:05.373290056Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_6737a8da5c1c4d7a85d69b25 |

Resultado global: APROBADO

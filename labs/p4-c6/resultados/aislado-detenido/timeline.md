# Circuit Breaker VOD · stop

Umbral 5 fallos, abierto 15s.

| Marca | Hora (UTC) |
| --- | --- |
| start | 2026-12-13T18:07:24.585+00:00 |
| fault | 2026-12-13T18:07:25.084+00:00 |
| restore | 2026-12-13T18:07:57.065+00:00 |
| restored | 2026-12-13T18:07:58.573+00:00 |
| end | 2026-12-13T18:08:08.316+00:00 |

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

Peticiones: 95 · con el circuito abierto: 54 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 48, fallando 2988, cortocircuitada 9.
Del fallo a la apertura: 6409 ms · de la restauración al cierre: 6395 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T18:07:29.450189361Z | circuit_failure | status=504 consecutiveFailures=1 | c6_3cbd68cae4494cfe8b63b376 |
| 2026-12-13T18:07:29.962873024Z | circuit_failure | status=504 consecutiveFailures=2 | c6_1c4df449e8264b229dc8cccf |
| 2026-12-13T18:07:30.474576124Z | circuit_failure | status=504 consecutiveFailures=3 | c6_5406636bd22843ff8caafb16 |
| 2026-12-13T18:07:30.969470169Z | circuit_failure | status=504 consecutiveFailures=4 | c6_32827b37ebfc4a708c5413a2 |
| 2026-12-13T18:07:31.494020895Z | circuit_failure | status=504 consecutiveFailures=5 | c6_6be93924fd8c488aae55398d |
| 2026-12-13T18:07:31.494095232Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_6be93924fd8c488aae55398d |
| 2026-12-13T18:07:46.49365639Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_6960400090994023a3270053 |
| 2026-12-13T18:07:46.49372966Z | circuit_probe |  | c6_6960400090994023a3270053 |
| 2026-12-13T18:07:49.494635316Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_6960400090994023a3270053 |
| 2026-12-13T18:08:04.964369981Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_e7dbcc9828bf42cabf8090e5 |
| 2026-12-13T18:08:04.964443742Z | circuit_probe |  | c6_e7dbcc9828bf42cabf8090e5 |
| 2026-12-13T18:08:04.967595956Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_e7dbcc9828bf42cabf8090e5 |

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

Peticiones: 95 · con el circuito abierto: 55 · llamadas ordinarias a VOD con el circuito abierto: 0.
Mediana de latencia (ms): sano 5, fallando 2984, cortocircuitada 6.
Del fallo a la apertura: 6640 ms · de la restauración al cierre: 7109 ms.

| Hora | Evento | Detalle | requestId |
| --- | --- | --- | --- |
| 2026-12-13T18:07:29.696044819Z | circuit_failure | status=504 consecutiveFailures=1 | c6_88e10d325d4741daaa467c04 |
| 2026-12-13T18:07:30.207401002Z | circuit_failure | status=504 consecutiveFailures=2 | c6_64c566767997478488204ccb |
| 2026-12-13T18:07:30.71122567Z | circuit_failure | status=504 consecutiveFailures=3 | c6_9ee71e09b5a1467e92410893 |
| 2026-12-13T18:07:31.221508848Z | circuit_failure | status=504 consecutiveFailures=4 | c6_4d86ac9423374445953d9ed9 |
| 2026-12-13T18:07:31.724558902Z | circuit_failure | status=504 consecutiveFailures=5 | c6_e4d6738a0ae541e9a54bfac6 |
| 2026-12-13T18:07:31.724596323Z | circuit_state | from=CLOSED to=OPEN consecutiveFailures=5 | c6_e4d6738a0ae541e9a54bfac6 |
| 2026-12-13T18:07:46.735456193Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_541acd014e4144dfb4ffd6b6 |
| 2026-12-13T18:07:46.735497843Z | circuit_probe |  | c6_541acd014e4144dfb4ffd6b6 |
| 2026-12-13T18:07:49.735556302Z | circuit_state | from=HALF_OPEN to=OPEN status=504 consecutiveFailures=5 | c6_541acd014e4144dfb4ffd6b6 |
| 2026-12-13T18:08:05.679817312Z | circuit_state | from=OPEN to=HALF_OPEN consecutiveFailures=5 | c6_e8da89c1b26b46cb8296d849 |
| 2026-12-13T18:08:05.679882154Z | circuit_probe |  | c6_e8da89c1b26b46cb8296d849 |
| 2026-12-13T18:08:05.681891531Z | circuit_state | from=HALF_OPEN to=CLOSED consecutiveFailures=0 | c6_e8da89c1b26b46cb8296d849 |

Resultado global: APROBADO

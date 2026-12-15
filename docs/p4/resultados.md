# Resultados reales P4 · AWS

Perfil abreviado acordado para la entrega: puntos de dos minutos y selección de componentes importantes. A1 conserva las ventanas de un minuto anteriores. Los valores siguientes provienen de respuestas reales; no son capacidades estimadas desde el tamaño de las máquinas.

Aplicación `f715bbb2d3884f4f6c6f6460f000c49157f528c5`, ocho m7i-flex.large (2 vCPU/8 GiB cada una): siete nodos de aplicación y un generador AWS separado. [Metodología](README.md), [arranque de la demo](../../infra/cloud/README.md) y [costo](costos.md).

## A1 · Balanceo Gateway

18 mediciones, tres repeticiones. El reparto con dos Gateways se mantuvo cerca de 50/50. La capacidad útil bajo el criterio A1 (errores <1 %) fue **600 respuestas completas/minuto** con una y dos réplicas: mejora **0 %**, por debajo de la meta de 15 %. Los parciales coinciden con HTTP 429 de Discovery, cuya cuota compartida es 600/min.

El último nivel ensayado con **0 % de errores fue 480/min**; a 600/min hubo una respuesta parcial entre aproximadamente 601 intentos por minuto. A 720/min el error fue aproximadamente 16,8 %. Se distingue ese primer error del criterio A1 de tolerancia <1 % y de la saturación de CPU.

![A1](../../assets/p4/a1.png)

[CSV](evidencia/a1.csv) · [Comparación](evidencia/a1-comparacion.json)

## A2 · Caché del Catálogo

Ocho puntos principales: caché apagada/caliente con 1, 5, 10 y 25 VU; **120 s por punto**, 30 s de calentamiento y una repetición pareada. Se retiraron las repeticiones adicionales por el plazo solicitado. La lectura fría y una repetición suplementaria permanecen separadas en los datos privados.

| VU | Válidas/min apagada → caliente | p95 ms apagada → caliente | SQL/válida apagada → caliente | Reducción SQL |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 117 → 117 | 14,36 → 15,27 | 1,0000 → 0,1026 | 89,74 % |
| 5 | 581 → 583 | 24,05 → 18,15 | 1,0000 → 0,0231 | 97,69 % |
| 10 | 1.163 → 1.155 | 24,79 → 29,68 | 1,0000 → 0,0104 | 98,96 % |
| 25 | 2.841 → 2.814 | 45,11 → 54,42 | 1,0000 → 0,0044 | 99,56 % |

Se cuentan consultas de snapshot y de versión. La meta SQL es ≥50 %; no se interpreta una reducción de SQL como una mejora automática de latencia. Este rango compara la caché; no demuestra una rodilla de capacidad del Catálogo.

![A2](../../assets/p4/a2.png)

[CSV](evidencia/a2.csv) · [Comparación](evidencia/a2-comparacion.json)

## SSR

5 puntos de carga, 120 segundos por escalón.
**Último 0 % → primer error: 300 → 600 VU.**

| Carga | Rendimiento | p95 ms | Error % | CPU generador % |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 58 válidas/min | 37,29 | 0,00 | 2,20 |
| 25 | 1.446 válidas/min | 60,67 | 0,00 | 5,47 |
| 100 | 5.578 válidas/min | 151,98 | 0,00 | 8,61 |
| 300 | 6.379 válidas/min | 3.192,70 | 0,00 | 12,74 |
| 600 | 4.099 válidas/min | 4.902,86 | 37,15 | 10,10 |

![SSR](../../assets/p4/ssr-channel.png)

[CSV](evidencia/ssr-channel.csv)

## Chat integrado

5 puntos de carga, 120 segundos por escalón.
**Último 0 % → primer error: 25 → 100 lectores.**
Chat se midió con HLS simultáneo. Hubo rechazos STREAMING_UNAVAILABLE y CHAT_READ_ONLY; las entregas faltantes respecto a lo ofrecido incluyen mensajes no aceptados, no demuestran pérdida de mensajes confirmados. Sin entregas, el percentil es indefinido. No es capacidad aislada de Chat.

| Carga | Rendimiento | p95 ms | Error % | CPU generador % |
| ---: | ---: | ---: | ---: | ---: |
| 5 | 6.000 entregas/min | 23,00 | 0,00 | 5,32 |
| 25 | 30.000 entregas/min | 50,00 | 0,00 | 6,65 |
| 100 | 119.850 entregas/min | 98,00 | 0,12 | 11,47 |
| 300 | 84.750 entregas/min | 207,00 | 76,46 | 10,67 |
| 600 | 0 entregas/min | — | 100,00 | 5,99 |

![Chat integrado](../../assets/p4/chat.png)

[CSV](evidencia/chat.csv)

## HLS · transporte aislado

5 puntos de carga, 60 segundos por escalón.
**Último 0 % → primer error: 25 → 100 clientes HLS.**
Se repitió la curva HLS por separado con el cliente corregido, en cinco escalones de 60 s para respetar el plazo. Los intentos iniciales que releían la ventana anterior se conservaron privados y se excluyeron de esta curva; no se interpretan como saturación del servidor.

| Carga | Rendimiento | p95 ms | Error % | CPU generador % |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 2,26 Mbit/s | 84,83 | 0,00 | 2,46 |
| 10 | 22,77 Mbit/s | 302,71 | 0,00 | 3,45 |
| 25 | 55,86 Mbit/s | 744,78 | 0,00 | 6,65 |
| 100 | 3,76 Mbit/s | 2.286,25 | 77,38 | 3,35 |
| 300 | 3,78 Mbit/s | 3.470,68 | 90,86 | 5,63 |

![HLS · transporte aislado](../../assets/p4/media-transporte.png)

[CSV](evidencia/hls.csv)

## MediaMTX, reconexión y grabación

Seis fuentes RTMPS reales se repartieron **3/3**. Tras drenar el origen 0, una reconexión cambió al origen 1 preservando sessionId, observada en **14,15 s**. Se verificaron HLS de las seis fuentes y un VOD con ambas generaciones; generación 1: 5 fotogramas decodificados, generación 2: 5 fotogramas decodificados.

La decodificación comprueba segmentos confirmados de cada generación; el timeline se valida aparte. No se confunde con un ensayo completo de navegación/seek a través de todas las discontinuidades. Ambos MediaMTX comparten host y volumen con Recorder: no se acreditó tolerancia a la pérdida de ese host.

## Alcance recortado

No se inició la mezcla nominal continua de diez minutos dentro del plazo. Los cinco escalones integrados de dos minutos no se presentan como esa aceptación.

## Arranque y operación

El ensayo de apagado/encendido y las comprobaciones posteriores se conservan en [arranque.json](evidencia/arranque.json).

## Límites y trazabilidad

La entrega prioriza las curvas anteriores. Se retiraron las repeticiones extra de A2 y los barridos independientes de login, Taxonomía, segmentos VOD e ingesta hasta el cupo máximo. Las verificaciones funcionales no se cuentan como curvas de capacidad. [Métricas de recursos](evidencia/recursos.csv) · [Imágenes por digest](evidencia/imagenes.json) · [Entorno](evidencia/entorno.json).

El presupuesto base de ocho nodos, discos e IPv4 es aproximadamente **USD 5,16 por seis horas**, antes de ECR y transferencia adicional. No se consultó el saldo real de Billing. El generador y los servidores están en la misma zona y las cargas usan tráfico privado.

# ADR-038 · Circuit Breaker del Gateway hacia VOD en Explorar

- Estado de la decisión: propuesta para revisión de C6.
- Alcance: SPEC-16 (agregado `P2ExploreScreen`). Perfil de ensayo de P4.
- Base: Gateway Go ([ADR-023](ADR-023-gateway-go-caddy.md)) y balanceo de A1 ([ADR-033](ADR-033-balanceo-gateway.md)).

## Contexto

La pantalla Explorar pide en paralelo la lista de VOD y la parte en vivo de Discovery. Si VOD
falla, la pantalla ya responde 200 con `meta.partial=true` y la sección `vods` en
`VOD_UNAVAILABLE`, pero cada visita vuelve a llamar a VOD. Si VOD no contesta, cada visita espera
el presupuesto completo de 3 s y ocupa una conexión del Gateway con un servicio que no se ha
recuperado. La guía de P4 pide proteger esa lectura con un Circuit Breaker y medirlo por réplica.

## Decisión

Cada réplica del Gateway mantiene en memoria un Circuit Breaker para la lectura `GET /api/vods`
de Explorar. No hay estado compartido: cada réplica decide con lo que observó ella misma.

| Estado | Comportamiento |
| --- | --- |
| Cerrado | Toda lectura llega a VOD. Se cuentan los fallos elegibles consecutivos; una respuesta de VOD reinicia la cuenta. |
| Abierto | Ninguna lectura llega a VOD. Explorar responde de inmediato 200 con `meta.partial=true`, `vods` en `VOD_UNAVAILABLE` y Discovery. |
| Semiabierto | Al vencer el intervalo pasa una sola sonda. Si VOD responde, el circuito se cierra; si falla, vuelve a abrir por otro intervalo. Las demás lecturas siguen parciales mientras la sonda está en curso. |

Cada cambio de estado abre una generación nueva. Una llamada guarda la generación en que fue
admitida y su resultado solo cuenta si el circuito sigue en esa generación. Así, una lectura lenta
admitida antes de un ciclo abierto → semiabierto → cerrado no reabre el circuito al terminar con 504.

Fallos elegibles: respuesta 5xx, cuerpo inválido o mayor de 2 MiB, conexión rechazada y
agotamiento del presupuesto de 3 s. Los 4xx no cuentan: prueban que VOD respondió y son errores
de la consulta del usuario (por ejemplo un título demasiado largo o un cursor vencido). Tampoco
cuenta una lectura cancelada porque el cliente se desconectó. Con el circuito abierto, una
consulta con cursor recibe la misma respuesta parcial que con VOD caído.

Valores iniciales: 5 fallos y 15 s abierto, configurables con `GATEWAY_VOD_BREAKER_FAILURES`
(1 a 100) y `GATEWAY_VOD_BREAKER_OPEN` (duración de Go, de 1 s a 10 min). Un valor inválido impide
el arranque. El contrato público no cambia: el código de la sección sigue siendo `VOD_UNAVAILABLE`,
así que Web y Mobile no se modifican.

Cada réplica escribe en su salida JSON los eventos `circuit_failure`, `circuit_state` (con
`from` y `to`), `circuit_probe` y `circuit_short_circuit`. Todos llevan `instance` y `requestId`,
el mismo que registra `gateway_request`. No incluyen URL, consulta, cookies ni credenciales.

## Opciones y consecuencias

Un circuito compartido entre réplicas (por ejemplo en Redis) abriría antes en todas, pero agrega
una dependencia de red justo en el camino que se quiere proteger. Con circuitos por réplica, cada
Gateway necesita sus propios 5 fallos para abrir: con dos réplicas, unas 10 visitas fallidas en
total. Una biblioteca externa como gobreaker resuelve lo mismo, pero el Gateway no tiene
dependencias fuera de la biblioteca estándar y la máquina de estados es pequeña.

El circuito solo protege Explorar. En la pantalla de VOD, VOD es esencial y su falla ya es un
error de la pantalla. En la pantalla de canal la lista de VOD es una sección; extender allí el
mismo mecanismo queda como trabajo posterior.

Durante los 15 s abiertos, una recuperación de VOD no se nota hasta la siguiente sonda. Un
intervalo más corto devuelve antes la pantalla completa, pero envía más sondas a un VOD que
quizás sigue caído.

Los procedimientos y resultados están en [el laboratorio C6](../../labs/p4-c6/README.md).

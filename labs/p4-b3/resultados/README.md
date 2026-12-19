# Reliability 1 · Recuperar Web SSR con una reserva fría

Vault TV sigue atendiendo las APIs cuando se detiene el servidor que renderiza las páginas.
Para restablecer el acceso web, preparamos dos instancias de Web SSR con la misma imagen.
La reserva permanece detenida y la sesión sigue almacenada en Core. Cuando una solicitud
llega a Web después de la conmutación, la reserva comprueba la misma sesión por el Gateway
y recupera los datos necesarios para renderizar la página.

| Elemento | Aplicación en Vault TV |
| --- | --- |
| Fuente | Un usuario que consulta Explorar y tiene una sesión web vigente. |
| Estímulo | Se detiene el proceso principal de Web SSR mientras el cliente solicita páginas. |
| Artefacto | Web SSR, su réplica de reserva y el destino privado que usan los Gateways para servir HTML. |
| Entorno | Operación normal del despliegue integrado, con los dos Gateways y los servicios de datos disponibles. La reserva está creada y detenida. |
| Respuesta | El controlador detecta dos sondeos fallidos, arranca la reserva y comprueba TLS y renderizado. Después conmuta el destino SSR de ambos Gateways. El usuario recupera las páginas con su sesión vigente. |
| Medida de respuesta | Primer HTML correcto de Explorar y del perfil en ≤60 s desde el primer fallo observado. Una segunda consulta debe responder desde la reserva. Se registran los fallos y los tiempos de detección, arranque y conmutación. |

## Tácticas y patrón aplicados

La detección de fallos usa sondeos consecutivos del listener privado de disponibilidad.
La recuperación activa la reserva y redirige las solicitudes nuevas en Gateway después
de comprobar que Web puede renderizar con sus dependencias. El **Replication Pattern
en modalidad Cold Spare** se aplica a Web SSR. Ambas instancias usan los mismos servicios
privados y sus propias hojas TLS. Caddy sigue enviando las peticiones al Gateway por el
recorrido definido en A1. [ADR-035](../../../docs/adr/ADR-035-reserva-ssr.md)

## Evidencia

En el commit `49f9b14` se ejecutaron tres rondas sobre Docker Desktop desde Ubuntu WSL
en un mismo anfitrión. Dos monitores observaron simultáneamente la pérdida de Web SSR.
En cada ronda se registró una orden de arranque. El cliente conservó la sesión y
comprobó dos respuestas de la reserva. La atribución se cotejó con el identificador de
cada petición y con las llamadas privadas de SSR a Explorar y Core.

| Ronda | Recuperación observada | Respuestas de página fallidas | Retorno a la principal |
| --- | --- | --- | --- |
| 1 | 6,332 s | 3 | Verificado |
| 2 | 6,211 s | 3 | Verificado |
| 3 | 6,129 s | 3 | Verificado |

Catálogo siguió respondiendo y ambos Gateways conservaron sus instancias durante las
tres rondas. El selector inválido devolvió 503 en Web. Con un certificado cuyo nombre
no coincidía, el controlador mantuvo la selección y reportó que la reserva seguía
indisponible. También reportó el fallo al intentar iniciar una reserva ausente.
El ensayo comprobó HSTS, rechazo de una CA ajena, cinco rutas privadas o desconocidas
bloqueadas y ningún puerto publicado para la reserva.

La topología probada cubre el fallo de proceso de Web SSR. Web y su reserva comparten
anfitrión y dependen de Gateway y Core. La regresión de seguridad sobre el commit integrado
del grupo se registra en
[STREAMING-43](https://plane.ivant.dev/sw-architecture-2026-2/projects/af8b99f4-40c1-4e2f-bb10-0888eed885db/issues/030ac90d-dfd3-493a-a3dd-41dcb466170b).

[Evidencia por corrida y petición](evidencia.json) · [Operación y transferencia a A1 y B4](../README.md)

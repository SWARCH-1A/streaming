# ADR-036 · Descubrimiento de los Gateways desde Web SSR con Consul

- Estado de la decisión: propuesta para revisión de B4.
- Alcance: SPEC-16, SPEC-18 y SPEC-24. Perfil de ensayo de P4.
- Base: A1 ([ADR-033](ADR-033-balanceo-gateway.md)) y B3 ([ADR-035](ADR-035-reserva-ssr.md)).

## Contexto

Web SSR compone sus páginas con los agregados del API Gateway. Hasta B3 los dos procesos SSR
llegaban a los Gateways por el alias de Docker `gateway-api`. Ese alias depende del motor de
contenedores, no comprueba la salud de cada instancia y no permite retirar una instancia que
sigue en ejecución. La guía de P4 pide que ambos SSR usen una lista dinámica de instancias
saludables, sin reiniciarse ni cambiar su configuración durante el ensayo.

## Decisión

Un servidor Consul 2.1.1 registra el servicio lógico `gateway-api`. Cada entrada describe una
instancia con su ID, el nombre privado `gateway` o `gateway-2`, el puerto 8097 y un chequeo
HTTPS de `/healthz` cada 3 s. El chequeo verifica el certificado con la CA del proyecto y el
nombre de la instancia. Un registrador aplica el estado deseado del operador: un archivo por
instancia inscrita. Inscribe las que faltan y retira las que el operador quitó. Repite el ciclo
cada 2 s, por lo que vuelve a converger tras un reinicio del registro.

El cliente de descubrimiento vive en el servidor SSR, junto a `serverGatewayGet`. Cada proceso
consulta `/v1/health/service/gateway-api?passing=true` cada 2 s, con una sola consulta en curso.
Reparte las lecturas de pantallas en turno rotatorio. Solo acepta destinos de la lista del
despliegue (`gateway:8097` y `gateway-2:8097`) cuyo chequeo `health:<ID>` esté presente y
saludable. Arma la URL desde esa lista y verifica la CA y el nombre antes de enviar cookies.
La espera de descubrimiento y la lectura al Gateway comparten el plazo de 3 s de SSR.

| Estado del registro | Comportamiento de SSR |
| --- | --- |
| Instancias saludables | Reemplaza la lista y reparte las lecturas. |
| Respuesta válida con cero instancias | Vacía la lista y responde 503 controlado de inmediato. |
| Registro inaccesible, lento o con 5xx | Usa la última lista hasta 15 s desde la última respuesta válida. Después responde 503. |
| Credencial rechazada, TLS inválido, ACL filtrada, redirección o datos inválidos | Descarta la lista anterior y responde 503 en las siguientes lecturas. Registra el motivo sin secretos. |

Consul usa solo HTTPS (8501). HTTP, DNS y gRPC están desactivados y la gossip va cifrada.
Las ACL niegan por defecto. El aprovisionamiento crea tres tokens: el del agente, uno de
escritura limitado a `gateway-api` para el registrador y uno de lectura para SSR. La credencial
administrativa queda en el servidor y en el trabajo de aprovisionamiento. La red interna
`discovery` une solo Consul, su aprovisionamiento, el registrador, los dos Gateways y los dos SSR.
Ningún puerto nuevo se publica en el anfitrión.

Caddy conserva el balanceo de entrada de A1 y los Gateways conservan la selección del SSR
de B3. Las demás lecturas SSR siguen usando `gateway-api`. Si `WEB_GATEWAY_DISCOVERY_URL`
no está configurada, SSR mantiene el upstream fijo.

El operador activa el perfil con `python3 infra/local/dev.py up --service-discovery`.
El arranque prepara las credenciales privadas y valida la red del perfil antes de levantarlo.

## Opciones y consecuencias

El alias DNS de Docker no ofrece salud por instancia ni retirada administrativa. Un registro
en el propio Gateway le daría credenciales de escritura y mezclaría responsabilidades. Consul
agrega un contenedor y una dependencia de las lecturas SSR. Un único servidor es un punto de
falla del registro: la vigencia de 15 s limita su efecto y después las páginas se sirven sin
los agregados del servidor. Una instancia caída puede recibir lecturas hasta que su chequeo
falle y SSR actualice la lista. El ensayo se hace en un solo anfitrión. Acredita fallas de
procesos y contenedores dentro de ese anfitrión, no la pérdida del anfitrión.

Los procedimientos y resultados están en [el laboratorio B4](../../labs/p4-b4/README.md).

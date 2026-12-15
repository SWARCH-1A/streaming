# Rendimiento P4 en AWS

El perfil mide la aplicación real a través de HTTPS/WAF, Caddy y Gateway. k6,
FFmpeg y Firefox se ejecutan en una EC2 generadora separada de los siete nodos
de aplicación. El PC del operador inicia y recoge trabajos; no genera la carga
ni transporta el video de las mediciones. [Operación AWS](../../infra/cloud/README.md),
[costo](costos.md) y [arnés reproducible](../../labs/p4-cloud/README.md).

## Entorno y unidades

Ocho m7i-flex.large, cada una con 2 vCPU y 8 GiB, en us-east-2a. El código de
aplicación se fija en `f715bbb2d3884f4f6c6f6460f000c49157f528c5`; once imágenes
se publican en ECR con etiqueta inmutable y se despliegan por digest. El arnés
y la configuración cloud se identifican aparte de las imágenes de aplicación.

Las tablas muestran **solicitudes ofrecidas y completadas por minuto**, total
de solicitudes observadas, duración real, errores y percentiles en milisegundos.
Una tasa por minuto se normaliza a partir de la ventana medida; no se presenta
como un conteo literal si la ventana dura dos minutos. En SSR se fija concurrencia
en VU con pausa de un segundo; Chat usa conexiones y mensajes/minuto; medios usa
fuentes, reproductores y Mbit/s. Concurrencia y tasa no son intercambiables.

Los escalones nuevos duran **120 segundos**, con calentamiento/enfriamiento aparte.
Se repiten los puntos alrededor del primer deterioro. A1 conserva sus 18 mediciones
originales de 60 segundos, ejecutadas antes del ajuste de duración. A2 mantiene
30 segundos de calentamiento y 120 segundos por punto de carga. La entrega
abreviada conserva una ronda pareada: ocho puntos en total. La lectura fría
es una única petición después del vencimiento. Las mediciones suplementarias
quedan conservadas aparte de los ocho puntos seleccionados.

## Curvas y aceptación

| Ensayo | Carga variable | Observaciones principales |
| --- | --- | --- |
| A1 · Explorar | 480, 600 y 720 solicitudes/min; 1/2 Gateways | JSON completo, parciales correlacionados por requestId, p95, errores, reparto; meta +15 % de capacidad útil |
| A2 · Catálogo | 1, 5, 10 y 25 VU; caché apagada/caliente | Contenido, orden y versión; SQL snapshot + versión por respuesta válida; meta de reducción ≥50 % |
| SSR canal | Cinco niveles de VU, pausa 1 s | HTML válido, latencia y rendimiento útil; recursos SSR y dependencias |
| Chat + HLS integrado | Cinco pares de lectores Chat/clientes HLS | 1 200 mensajes/min; entrega a cada lector, ACK, pérdidas, duplicados, medios nuevos y leases |
| Firefox | Control de reproducción decodificada | Primer fotograma, frames, pausas y heartbeats; no acredita una curva de cien reproductores |
| Nominal integrado, si permite el plazo | API 600 solicitudes/min + Chat 1 200 mensajes/min + 100 clientes HLS | Diez minutos simultáneos; el resultado declara expresamente si se ejecutó o se omitió |

Los niveles se espacian ampliamente al principio y se añade un punto intermedio
entre el último aceptado y el primer rechazado. La banda de las curvas de entrega señala el último nivel con **0 % de errores**
y el primero con error. No se sustituye ese criterio por un porcentaje tolerable.
La comparación formal A1 conserva su criterio propio de errores <1 %, cero
iteraciones descartadas y p95 ≤500 ms; ambos umbrales se distinguen en el informe. La carga nominal RNF-011 conserva su criterio más estricto:
ninguna operación válida puede fallar, aunque los percentiles cumplan.

Una **rodilla estimada** requiere observar aumento de latencia junto con escaso
crecimiento o caída del rendimiento útil, y contrastarlo con CPU, memoria, cuotas
y el generador. El intervalo entre última carga aceptada y primer fallo es un
umbral operativo; no demuestra por sí solo saturación de CPU. Si una cuota o el
generador impide alcanzar la rodilla del servidor, se declara el límite y queda
sin determinar esa capacidad. No se dibujan puntos de carga que no se ejecutaron.

Las latencias de las curvas HTTP se conservan para todas las respuestas y para
las válidas por separado. Los rechazos rápidos no se interpretan como mejora.
Un HTTP 200 con contenido parcial cuenta como fallo funcional. Para Chat, la
latencia de entrega se acompaña siempre de las entregas ausentes y duplicadas.

## Aislamiento, población y paralelismo

A1, A2 y Firefox usan una sola dirección primaria del generador. En estrés HTTP/HLS, hasta seis
direcciones privadas **realmente asignadas por EC2** representan clientes distintos.
k6 enlaza sus sockets a ellas mediante
[local IPs](https://grafana.com/docs/k6/latest/using-k6/k6-options/reference/#local-ips).
No se simulan identidades con X-Forwarded-For ni se desactivan cuotas. Se informa
la población de IP de cada ensayo. El WAF conserva 100 solicitudes/s y 512
conexiones por cliente; Discovery conserva su cuota de 600 solicitudes/minuto.

A1, A2 y SSR se ejecutan separados. Para cumplir el plazo, Chat y HLS se
ejecutan juntos en cinco pares de carga, con la misma ventana de 120 s y una
única población de cinco fuentes. Sus gráficas se identifican como **mezcla
integrada**: no representan capacidades aisladas. El ensayo nominal, cuando
se ejecuta, combina API, WebSocket y HLS durante diez minutos.
La saturación del generador durante esa mezcla obliga a interpretar o repetir
el flujo afectado; no acredita un límite del servidor.

## Medios y datos de ensayo

Se crean cuentas, canales, una watch party y emisiones **ficticias**. Las contraseñas,
sesiones y claves de publicación quedan en estado privado ignorado por Git. Los
servicios conservan la propiedad de sus bases; el fixture Core se prepara en Core
y las operaciones de Streaming/VOD/Chat pasan por sus contratos.

Se precompila un patrón 720p30 H.264/AAC de aproximadamente 2,3 Mbit/s. FFmpeg lo
publica con `-re -c copy`, sin codificar durante la medición. Se comprueban seis
fuentes distribuidas entre dos MediaMTX, HLS de las seis, drenaje de un origen y
reconexión preservando sessionId. La grabación del flujo reconectado debe retener
ambas generaciones; después permanecen cinco fuentes para las cargas integradas.

El ensayo HLS de transporte descarga medios reales y mantiene leases, pero no
decodifica fotogramas. Firefox mide reproducción decodificada por separado. Cien
clientes de transporte no acreditan por sí solos RNF-017 para cien reproductores
decodificados. La EC2 de 2 vCPU que ejecuta Firefox puede limitar ese ensayo;
esa limitación se conserva en la evidencia.

## Integridad de la evidencia

Los trabajos k6 y los muestreadores se lanzan desacoplados de SSH, con identificador
único y bloqueo de proceso. Un corte breve en el PC no cancela la medición. El
arnés recoge resultados persistidos en AWS y reanuda los puntos ya terminados.
Las direcciones públicas de TLS se mantienen, pero el tráfico de carga se dirige
por IP privada dentro de la misma zona; no depende del ancho de banda del operador.

Se registran percentiles, conteos, errores por estado, respuestas parciales,
iteraciones descartadas, consumo del proceso k6, CPU/memoria del generador y
muestras Docker por componente. Cada muestra conserva su timestamp; el sondeo
espera cinco segundos después de obtener estadísticas y su intervalo efectivo
incluye el costo de esa obtención.

Los datos crudos privados se conservan en `test-results/p4-cloud` y en los trabajos
del generador. La evidencia publicada debe incluir CSV/JSON de métricas, identidad
de entorno y figuras PNG/SVG, excluyendo credenciales, cuerpos privados, logs y
perfiles de navegador. [Generación de figuras](../../labs/p4-cloud/README.md).

P3 sirve como referencia de recorridos y presentación de curvas. Su README usa
req/s y ventanas cortas (por ejemplo, 16–24 s en HTTP); no se atribuyen a P3 las
ventanas de dos minutos de esta campaña. El hardware, distribución, WAF, dataset y
generador difieren, por lo que una comparación absoluta exige esas salvedades.
El [inventario verificable](inventario-p3.csv) conserva 20 escenarios/174 mediciones,
frente al anuncio histórico de 21/180.

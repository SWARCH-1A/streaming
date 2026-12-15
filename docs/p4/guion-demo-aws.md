# Vault TV · Guion de sustentación P4

Antes de ensayar, consulta el [manual de operación AWS](operacion-aws.md) o el [manual local](operacion-local.md). Ambos incluyen la preparación y los comandos para repetir los escenarios.

**Martes 15 de diciembre de 2026 · 13 min de presentación y 4 min de preguntas.** Inicio G1 a las 07:10 y G2 a las 11:10. Todo el equipo debe estar antes del inicio y saber operar ambas pruebas. El profesor asigna los bloques en clase. Usen un solo portátil de operación con las sesiones y comandos preparados.

## Presentación de 13 minutos

| Tiempo | Bloque | Qué mostrar |
| --- | --- | --- |
| 0:00–1:00 | Introducción | Vault TV permite emitir, ver directos y VOD, y conversar por chat. |
| 1:00–3:00 | Seguridad · C&C y despliegue | Sigan una petición desde las entradas HTTPS hasta el servicio privado. Señalen WAF, límites de confianza, TLS y la separación de servicios y almacenes. Muestren las evidencias de regresión de P3 disponibles. |
| 3:00–5:00 | Rendimiento y escalabilidad · C&C y despliegue | Caddy reparte peticiones HTTP por round robin a dos Gateways en EC2 distintas. Para Catálogo, muestren Core, Redis y PostgreSQL. Incluyan la EC2 generadora `load-http` y los resultados medidos de A1/A2. |
| 5:00–7:00 | Confiabilidad · C&C y despliegue | Expliquen el controlador y selector SSR, Consul, los tres nodos RabbitMQ y el Circuit Breaker a VOD que cada Gateway mantiene por separado. En el despliegue señalen los anfitriones y la única zona probada. |
| 7:00–8:00 | Interoperabilidad · C&C | OBS publica por RTMPS. MediaMTX recibe la emisión y otro cliente la reproduce por HLS. Usen el recorrido OBS → MediaMTX → reproductor. |
| 8:00–13:00 | Demostración | 2 min para rendimiento, 2 min 30 s para B3 y 30 s para decir las dos medidas y sus límites. |

El enunciado pide dos escenarios de rendimiento, cuatro de confiabilidad, uno de interoperabilidad y conservar la seguridad de P3. En el artefacto de entrega también pide las vistas Layered y Decomposition. La demostración en clase compara artefactos con y sin táctica. A2 Cache-Aside y C6 Circuit Breaker son los patrones que eligió el equipo. Para exponer todas las decisiones de calidad bastan las vistas y las evidencias del candidato, con su entorno identificado.

## Operación antes de entrar al salón

Trabajen en la raíz de `streaming`, en `deploy/cloud-2`, con el kit del equipo descomprimido en `infra/cloud/.state/` y la IP autorizada, como dice la sección 1 del [manual de operación AWS](operacion-aws.md). El [script de la demo](../../labs/p4-cloud/demo-p4-aws.py) está en el repositorio.

```bash
export AWS_PROFILE=vault-tv-terraform
export AWS_REGION=us-east-2
export AWS_PAGER=""
aws sts get-caller-identity --query Arn --output text

# Consulta que también funciona desde otro portátil que tenga ese perfil.
aws ec2 describe-instances \
  --filters 'Name=tag:Installation,Values=vault-tv-p4-perf-20261214' \
            'Name=instance-state-name,Values=pending,running,stopping,stopped' \
  --query 'sort_by(Reservations[].Instances[].{Nombre:Tags[?Key==`Name`]|[0].Value,ID:InstanceId,Estado:State.Name,AZ:Placement.AvailabilityZone}, &Nombre)' \
  --output table

# Arranque de aplicación y HTTPS con las imágenes ECR existentes.
python3 infra/cloud/power.py start
python3 infra/cloud/power.py status
```

Hagan esto con al menos 20 minutos de margen para ensayar desde la red que usarán en clase. En el expediente, el ciclo completo de apagar y volver a tener HTTPS tardó **3 min 34 s**. Esperen `Start verified`, abran la URL Web `https://…:3445` que imprime `start` y entren con un usuario de prueba. Dejen esa pestaña abierta para B3. El arranque arma una parada automática a seis horas. Si hace falta, renueva el certificado y actualiza la IP de SSH del operador. Las entradas públicas mantienen sus IP elásticas.

```bash
python3 labs/p4-cloud/demo-p4-aws.py primario
python3 labs/p4-cloud/demo-p4-aws.py reparto
```

`primario` comprueba que se pueda renderizar por HTTPS desde `web` y deja la reserva detenida. `reparto` envía 12 lecturas y comprueba que ambas réplicas de Gateway aparezcan en las trazas. Antes del ensayo de A2, dejen el Catálogo sin otros clientes para que los contadores SQL correspondan a la muestra.

## Rendimiento en vivo

La guía interna propone **A2 + B3**. Ensayen `a2` antes de clase y cronometren el cambio de Core. Si excede sus dos minutos, pueden presentar **A1 + B3**. En ambos casos abran la gráfica formal correspondiente antes de empezar y usen la muestra corta para identificar la táctica y su efecto.

| Campo | A2 · Cache-Aside | A1 · Load Balancer |
| --- | --- | --- |
| Fuente | Clientes del Catálogo | Visitantes de Explorar |
| Estímulo | Dos lotes iguales de lecturas `GET /api/taxonomy` | Dos lotes iguales de `GET /api/screens/explore` |
| Artefacto | Core y PostgreSQL con caché apagada y con Redis caliente | Entrada Caddy y agregado Explorar con un Gateway y con dos Gateways activos |
| Entorno | AWS con HTTPS/WAF, dos Gateways y fixture estable | AWS con HTTPS/WAF, Caddy, Consul y proveedores de Explorar sanos |
| Respuesta | Ambas variantes devuelven el mismo Catálogo. Con caché hay aciertos y se ahorran lecturas SQL. | Caddy usa solo `gateway` en la primera variante y reparte entre `gateway` y `gateway-2` en la segunda. |
| Medida | Respuestas válidas y SQL de snapshot + versión por respuesta. Meta de reducción ≥50 %. | Conteo por réplica y respuestas completas en pantalla. La serie formal mide capacidad útil, p95 y errores. |

```bash
python3 labs/p4-cloud/demo-p4-aws.py a2       # Caché apagada/caliente, 24 lecturas por variante
python3 labs/p4-cloud/demo-p4-aws.py a1       # Alternativa: un Gateway/dos Gateways, 12 lecturas por variante
python3 labs/p4-cloud/demo-p4-aws.py reparto  # Atribución con dos Gateways activos
```

- **A2.** Proyecten `válidas`, `hits`, `bypass` y `SQL/válida`. El comando hace una pausa mientras Core vuelve a estar listo tras el cambio. Esperen `Configuración inicial del Catálogo restaurada` antes de pasar a B3. En AWS con 5 usuarios virtuales se midió **1,0000 → 0,0231 SQL por respuesta válida**, reducción **97,69 %**. Cada punto formal duró 120 s. A 25 VU el p95 subió de 45,11 a 54,42 ms mientras las lecturas SQL bajaron. [Resultados de A2](resultados.md#a2--caché-del-catálogo)
- **A1.** Una fila con `requestId → instance` identifica el Gateway real. Con dos réplicas deben aparecer ambos IDs. El comando deja las dos réplicas activas al finalizar. En la campaña formal, el reparto quedó cerca de 50/50. Ambas variantes alcanzaron **600 respuestas completas/min** bajo el criterio A1, con mejora de capacidad útil del **0 %** frente a la meta de **15 %**. Las trazas vincularon los parciales con la cuota compartida de Discovery. [Resultados de A1](resultados.md#a1--balanceo-gateway)

El `X-Request-ID` permite buscar el mismo `requestId` en el evento JSON `gateway_request`. `instance` responde **qué Gateway**. En páginas, `ssrTarget=primary|spare` responde **qué SSR seleccionó ese Gateway**. Acompañen la traza con `HTTP 200` y HTML válido para evidenciar quién efectivamente sirvió la página. Cada valor de `instance` se asocia con el contenedor en `vault-app-a` o `vault-app-b`. El comando muestra la correlación sin imprimir cookies ni cuerpos de respuesta.

## Confiabilidad en vivo · B3

| Campo | Escenario |
| --- | --- |
| Fuente | Operador de la prueba que simula la caída del proceso SSR primario |
| Estímulo | Detener el mismo contenedor `web` mientras un cliente solicita la página pública |
| Artefacto | Los dos Web SSR en `app-a` y `app-b`. Primera variante con el controlador desactivado. Segunda variante con controlador y selector de reserva. |
| Entorno | HTTPS/WAF y dos Gateways activos; `app-a` y `app-b` encendidas, y `web-spare` inicialmente detenido |
| Respuesta | En la primera variante el HTML deja de servirse durante la observación. En la segunda el controlador detecta dos fallos, arranca `web-spare`, espera preparación y cambia la selección; vuelve el HTML público. |
| Medida | Tiempo del primer fallo público observado al primer HTML válido atribuido a `spare`, con meta ≤60 s. Confirmar que la pestaña autenticada siga en sesión al refrescar. |

```bash
python3 labs/p4-cloud/demo-p4-aws.py b3
# Tras mostrar la página recuperada y recargar la pestaña con sesión:
python3 labs/p4-cloud/demo-p4-aws.py primario
```

En la primera fase, señalen los fallos HTTP y que el selector continúa en `primary`. El script repone el primario para empezar la segunda fase desde el mismo estado. En la segunda, el script arma `deploy.py ssr --watch` antes de inyectar la caída. Señalen los dos sondeos fallidos, el arranque de `web-spare`, la traza `... → spare` y el tiempo observado. `--watch` corre desde el portátil y termina tras la conmutación. La falla de este ensayo es del contenedor SSR. Ambos anfitriones siguen en `us-east-2a`. Una caída de `app-a` también afectaría al Gateway 1, RabbitMQ 1 y Notificaciones.

Si B3 termina con error o lo interrumpen con Ctrl+C, ejecuten `primario` antes de repetir la prueba. El contenedor principal puede haber quedado detenido.

Para explicar C6 en la lámina de confiabilidad, el circuito está en la lectura Gateway → VOD de Explorar. Cada Gateway abre tras cinco fallos elegibles, evita llamadas ordinarias a VOD y sigue devolviendo Discovery en un HTTP 200 parcial. A los 15 s admite una sonda. El ensayo aislado publicado comprobó cero llamadas ordinarias durante apertura y 100 % de respuestas parciales con Discovery. Indiquen el entorno aislado al citar sus cifras. [Resultados de C6](../../labs/p4-c6/README.md)

## Comandos de operación de EC2

Consulten primero el inventario y elijan el ID exacto. Este ejemplo selecciona `app-a`. El ejercicio en vivo de B3 ya detiene solo el contenedor `web`.

```bash
ID_EC2=$(aws ec2 describe-instances \
  --filters 'Name=tag:Installation,Values=vault-tv-p4-perf-20261214' \
            'Name=tag:Name,Values=vault-app-a' \
            'Name=instance-state-name,Values=running,stopped' \
  --query 'Reservations[].Instances[].InstanceId' --output text)

# Para una operación independiente sobre la VM después del ensayo.
if [[ "$ID_EC2" =~ ^i-[0-9a-f]+$ ]]; then
  aws ec2 stop-instances --instance-ids "$ID_EC2"
  aws ec2 wait instance-stopped --instance-ids "$ID_EC2"
fi

# Para recuperar servicios, red y comprobaciones de aplicación del conjunto.
python3 infra/cloud/power.py start

# Al finalizar el trabajo del equipo, detener la instalación y confirmar.
python3 infra/cloud/power.py stop
python3 infra/cloud/power.py status  # repetir hasta ver stopped en los ocho nodos
```

Para encender solo la VM se usa `aws ec2 start-instances --instance-ids "$ID_EC2"` seguido de `aws ec2 wait instance-running --instance-ids "$ID_EC2"`. `running` es el estado de EC2. Para verificar que el servicio esté listo, usen el flujo `power.py start` y su comprobación HTTPS. [Operación EC2 en AWS](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/Stop_Start.html)

Dejen abiertas las [gráficas A1/A2](resultados.md), el [JSON de arranque](evidencia/arranque.json) y las evidencias locales de [B3](../../labs/p4-b3/README.md) y [C6](../../labs/p4-c6/README.md). Si hay un fallo de red o acceso en clase, identifiquen qué resultados corresponden al ensayo guardado y qué paso alcanzó a ejecutarse en vivo.

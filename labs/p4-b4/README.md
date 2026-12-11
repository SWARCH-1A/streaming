# B4 · Service Discovery de los Gateways con Consul

Web SSR compone sus páginas con los agregados del API Gateway. En este perfil, cada proceso
SSR pregunta a Consul qué instancias de `gateway-api` están sanas y reparte entre ellas sus
lecturas de pantallas. El recorrido público no cambia: cliente → WAF → Caddy → Gateway →
SSR o dominio. Caddy conserva el balanceo de A1 y los Gateways conservan la selección de
SSR principal o de reserva de B3. [ADR-036](../../docs/adr/ADR-036-descubrimiento-gateway-consul.md)

[Sección de Reliability, Deployment y resultados medidos](resultados/README.md)

## Componentes

| Elemento | Archivo | Función |
| --- | --- | --- |
| Cliente SSR | `apps/web/src/server/gatewayDiscovery.server.ts` | Consulta la salud, valida cada entrada contra la lista del despliegue, reparte las lecturas y aplica la vigencia. |
| Perfil Compose | `infra/local/compose.service-discovery.yaml` | Agrega `consul`, `discovery-provision` y `discovery-registrar`, la red interna `discovery` y la configuración de ambos SSR. |
| Secretos y configuración | `infra/local/discovery_config.py` | Emite el certificado `consul`, genera una vez la semilla privada y deriva un archivo por contenedor. |
| Políticas | `infra/discovery/policies/*.hcl` | Agente, registrador (escritura de `gateway-api`) y SSR (lectura de `gateway-api`). |
| Aprovisionamiento | `infra/discovery/provision.sh` | Crea o actualiza políticas y tokens. Es idempotente. |
| Registrador | `infra/discovery/registrar.sh` | Inscribe y retira instancias según `discovery-targets/` cada 2 s. |
| Vista de operador | `infra/discovery/watch.sh` | Imprime cada cambio de salud del grupo (consultas bloqueantes). |
| Segmentación | `infra/local/network_policy.py` | Verifica la membresía exacta de `discovery` y que el registro no tenga otra red ni puertos. |

## Preparar y ejecutar

Para activar B4 en el despliegue local, ejecutar desde la raíz:

```sh
python3 infra/local/dev.py init
python3 infra/local/dev.py build
python3 infra/local/dev.py up --service-discovery
python3 infra/local/dev.py status
```

`up --service-discovery` inicializa los secretos de Consul y valida la segmentación. Repetir
el indicador al aplicar otra configuración, incluida la de LAN. `down` conserva los volúmenes.
`up` sin el indicador vuelve al upstream fijo. El laboratorio de abajo combina B4 con la reserva
fría de B3 en un proyecto aislado.

Desde el checkout en Linux o Ubuntu WSL, con Docker Compose, Python 3.12 y OpenSSL:

```sh
python3 labs/p4-b4/exercise.py
```

El programa crea un proyecto desechable bajo `/tmp/vaulttv-p4-b4-<uid>`, con su CA,
sus secretos y sus volúmenes. Construye las imágenes desde el checkout y levanta los
manifiestos raíz con los perfiles de B3 y B4. `--rounds N` cambia el número de rondas
(3 por defecto), `--prepare-only` construye sin arrancar y `--keep` conserva el proyecto
para inspección. La evidencia depurada queda en `test-results/p4-b4/<proyecto>/evidence.json`.
Las claves, los tokens y los archivos de estado de Compose quedan en el directorio privado.

Para inscribir o retirar una instancia, el operador crea o borra su archivo en
`<estado>/discovery-targets/`. El registrador aplica el cambio en el siguiente ciclo.
Para observar la salud del grupo:

```sh
docker compose -p <proyecto> -f <proyecto>/compose.json exec -T discovery-registrar sh /opt/discovery/watch.sh
```

## Qué mide cada caso

| Caso | Acción | Medida |
| --- | --- | --- |
| Línea base | Ambas instancias sanas | Lecturas SSR atribuidas a `gateway` y `gateway-2` por `requestId`. |
| Baja | `docker compose stop gateway-2` | Desde `FinishedAt` del contenedor hasta que SSR publica una lista sin la instancia. Objetivo ≤15 s. |
| Reincorporación | `docker compose start gateway-2` | Desde que Consul la marca sana hasta la primera lectura SSR atendida. Objetivo ≤15 s. |
| Retirada del registro | Borrar el archivo de la instancia | Igual que la baja, con la instancia todavía en ejecución. |
| Alta | Crear el archivo de la instancia | Desde la salud en Consul hasta la primera lectura SSR atendida. Objetivo ≤15 s. |
| Registro detenido | `docker compose stop consul` | Uso de la última lista, vencimiento a los 15 s y recuperación. |
| Identidad del registro | Consul con un certificado de otro nombre | Al detectar el fallo TLS, SSR descarta la lista y las lecturas siguientes reciben 503. |
| Cero instancias sanas | Retirar ambas | SSR responde 503 de inmediato y no reutiliza la lista anterior. |
| Identidad de un Gateway | `gateway-2` con el certificado de `gateway` | El chequeo falla y SSR no la selecciona. |
| Credenciales | Token de SSR y del registrador | SSR no puede inscribir; el registrador no puede escribir otro servicio. |
| Reserva fría | Procedimiento de B3 | `web-spare` descubre ambos Gateways, sirve HTML con la sesión y se retorna al principal. |

Una página cuenta como completa solo si el HTML de `/search?q=b4fixture` contiene el canal
de la cuenta de prueba. Ese resultado solo aparece cuando SSR obtuvo el agregado, porque el
cliente no hidrata. Para cada lectura, SSR registra `gateway_read` con el destino elegido.
El Gateway registra la misma petición como `route=explore`, `origin=internal` e `instance`.
La página entra por `route=web`, `origin=edge` y `ssrTarget`.
Cada alta y baja registra el mismo ID, hora de arranque y contador de reinicios de SSR
antes y después del cambio. La caída del registro mide la vigencia desde el último
resultado verificado de Consul.

## Transferencia

Para A1: los nombres TLS son `gateway`, `gateway-2` y `consul`, todos con la CA del perfil.
Consul escucha solo en 8501 dentro de `discovery`. Los Gateways siguen en 8097 sin publicar.
Para la regresión de [STREAMING-43](https://plane.ivant.dev/sw-architecture-2026-2/projects/af8b99f4-40c1-4e2f-bb10-0888eed885db/issues/030ac90d-dfd3-493a-a3dd-41dcb466170b),
`network_policy.py` valida la membresía y el laboratorio comprueba puertos, redes, TLS y
alcance de los tokens. La prueba LAN final y k6 corresponden al candidato integrado.

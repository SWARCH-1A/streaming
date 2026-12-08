# A1 · Balanceo del API Gateway y entrega a A2

El escenario mide `GET /api/screens/explore` como visitante. Una respuesta válida incluye Discovery, VOD, el identificador de la petición y `meta.partial=false`. Una lista vacía es un resultado válido. Un HTTP 200 con una sección indisponible cuenta como error funcional.

## Desplegar y elegir variante

Desde la raíz del repositorio, en Linux o Ubuntu WSL, con Docker Compose y OpenSSL disponibles:

```sh
python3 infra/local/dev.py init
python3 infra/local/dev.py build
python3 infra/local/dev.py up --gateway-replicas 1
python3 infra/local/dev.py status
python3 infra/local/dev.py up --gateway-replicas 2
```

El mismo origen sirve las dos variantes. Por defecto es `https://localhost:3445`. Para un cliente físico se usa el nombre LAN, su dirección y la CA pública según el [manual local](../../infra/local/README.md). Compartir únicamente `ca.crt`. El WAF recibe el TLS externo. Caddy verifica el certificado de cada Gateway, bloquea rutas reservadas y elige una réplica saludable. El Gateway enruta Catálogo a Core, compone Explorar con Discovery y VOD y envía páginas a SSR. Un equipo con OBS usa el listener RTMPS de MediaMTX para emitir.

| Entrega | Contrato de integración |
| --- | --- |
| A2 · Catálogo y k6 | `/api/taxonomy` y `/api/screens/explore` por el mismo origen. Mantener caché apagada al comparar réplicas. Para medir caché, fijar el número de Gateways y variar únicamente el estado de la caché. |
| B3 · Web SSR | El destino privado de páginas se configura con `GATEWAY_WEB_URL`, por defecto `https://web:3443`. Las lecturas internas de SSR usan `https://gateway-api:8097`. |
| B4 · Descubrimiento | Servicios y nombres TLS `gateway` y `gateway-2`, puerto privado 8097, salud HTTPS `/healthz` y CA local. Ambos certificados admiten el alias `gateway-api`. La salud acredita que el proceso responde. |
| C5/C6 · Evidencia y VOD | El relay del WAF conserva su red y su cola. El Gateway consulta VOD para la pantalla y mantiene el comando de retirada en el listener privado. OBS y la demostración de interoperabilidad corresponden a C6. |

## Medir Explorar

Instalar k6 en el sistema donde se ejecuta Python. El ensayo de referencia usa Linux y k6 2.4.0. Conservar el mismo perfil, SHA, conjunto de datos y límites durante las dos variantes. La opción `--dataset` identifica el estado de prueba, y el programa compara la huella del contenido público antes de cada variante. Para reproducir la referencia, usar un perfil de ensayo sin emisiones activas ni grabaciones publicadas. Evitar emisiones y escrituras durante la serie.

```sh
python3 labs/p4-a1/bench.py series --dataset referencia-sin-emisiones-ni-vods --levels 1,3,5,10
```

La serie alterna el orden de las variantes en tres repeticiones. Cada nivel comprende 30 s de calentamiento y 60 s de medida. Cada usuario espera 500 ms entre respuestas. El tiempo de espera se aplica por igual a ambas variantes; la latencia HTTP se mide por separado. Se guardan los errores y las mediciones parciales. Los límites de Discovery y del WAF siguen activos.

Para separar generador y servidor, A1 ejecuta el selector de réplicas y A2 ejecuta en el generador de la LAN:

```sh
python3 labs/p4-a1/bench.py sample --origin "$ORIGEN" --ca "$CA_PUBLICA" --dataset "$DATASET" --server-sha "$SHA" --replicas 2 --vus 3 --repeat 1 --out "$SERIE"
```

Entregar la carpeta de esa corrida al servidor antes de cambiar la variante. Ejecutar allí `python3 labs/p4-a1/bench.py collect RUTA_DE_LA_CORRIDA`. Reunir las carpetas de ambas variantes bajo un directorio y ejecutar `python3 labs/p4-a1/bench.py report DIRECTORIO`. El modo `series` toma muestras de Docker automáticamente. En modo remoto, el operador del servidor registra CPU/memoria durante la ventana con `docker stats`. Un ejemplo de consulta local de los contadores de A2:

```sh
docker compose --env-file infra/p1/.state-local/environment.env -p streaming-local logs --no-log-prefix --since 2m gateway gateway-2
```

La recogida automática selecciona por identificador de la corrida, `origin=edge`, `route=explore` y método GET. Excluye los sondeos de salud, el calentamiento y las lecturas internas de SSR. No publicar logs completos.

| Archivo | Uso |
| --- | --- |
| `case.json` y `measure/k6.json` | SHA, huella del dataset, generador, ventana, respuestas completas, errores HTTP y de contenido, 429, media y p95. |
| `measure/resources.csv` y `distribution.json` | Muestras de recursos y solicitudes observadas en cada réplica. Comparar el total con los envíos de k6. |
| `runs.csv` y `levels.csv` | Una fila por corrida y resumen por nivel con mediana y rango de RPS válidas. Graficar VU en X y mediana de p95 en Y, una serie por variante. |
| `comparison.json` | Mayor RPS válida observada entre los niveles que cumplen p95 ≤500 ms y errores <1 % en las tres repeticiones. La meta provisional es una mejora ≥15 %. |

El reparto orientativo es 40–60 % por réplica. Una distribución uniforme acredita el balanceo, aunque la capacidad quede limitada por Core, VOD, el WAF o el generador. Un 429 en el borde y un 200 parcial por una dependencia se contabilizan por separado. El resultado describe los niveles medidos y el equipo utilizado.

## Volver a acreditar seguridad en P4

Repetir las pruebas en el SHA que integre el grupo y registrar fecha, cliente, origen, CA y resultado. A1 tiene a cargo el Reverse Proxy. El control de acceso se aplica en Caddy y las peticiones públicas admitidas atraviesan un Gateway. La corrección del profesor afecta también la interpretación de la antigua prueba de Catálogo.

| Responsable | Evidencia de cierre |
| --- | --- |
| A1 · Reverse Proxy | Desde un segundo equipo en la LAN, Catálogo y Explorar devuelven 200 con datos correctos. Las cuatro rutas históricas, `/internal/vod/content-removals`, `/actuator/health`, `/metrics` y `/api/unknown`, devuelven 404 en Caddy. Se comprueba el cierre de los seis puertos de proveedores y la salud desde dentro. |
| B4 y A1 · Canal seguro | Verificar CA, nombres de las dos réplicas y HSTS. Un cliente que carece de la CA del ensayo rechaza la conexión. |
| B4 y C5 · Segmentación | Validar la configuración integrada y contrastar accesos permitidos y denegados, incluidos los nuevos servicios de P4. |
| A2 y B4 · Zero Trust | Verificar identidades y permisos mínimos para Chat/Redis, caché y descubrimiento en el despliegue integrado. |
| C5 y C6 · Logger y Auditor | Correlacionar cinco operaciones VOD denegadas con cinco eventos y medir el plazo de la guía. |
| A1 y C5 · WAF | Una solicitud legítima llega al Gateway. Un bloqueo del WAF se relaciona por requestId con una sola entrada en Auditoría desde una sesión ADMIN autorizada. |

La carpeta incluye `Comprobar-LAN.ps1`. Desde un segundo Windows, copiar el comprobador y la CA pública al mismo directorio y ejecutar `.\Comprobar-LAN.ps1 -Servidor IP_DEL_SERVIDOR -Version SHA`. El JSON registra HTTP y contenido, el marcador de las reglas de Caddy y las seis conexiones TCP contra ese único servidor. Un fallo de TLS o de acceso al origen interrumpe la prueba antes de interpretar los puertos.

Para interoperabilidad, el profesor admite tanto exponer como consumir un servicio externo. En la opción acordada, OBS consume la ingesta RTMPS de Vault TV. C6 acredita apertura, audio y video HLS, y cierre de sesión. A1 aporta la comprobación del recorrido de reproducción. Al finalizar el ensayo local, `python3 infra/local/dev.py down` conserva los volúmenes.

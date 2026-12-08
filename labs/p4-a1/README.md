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
| `runs.csv` y `levels.csv` | Una fila por corrida y resumen por nivel con mediana y rango de RPS válidas. El subcomando `plot DIRECTORIO` genera `latencia.png` con VU en X, p95 en Y y el rango entre repeticiones. Requiere Matplotlib únicamente en el equipo que prepara la figura. |
| `comparison.json` | Mayor RPS válida observada entre los niveles que cumplen p95 ≤500 ms y errores <1 % en las tres repeticiones. La meta provisional es una mejora ≥15 %. |

El reparto orientativo es 40–60 % por réplica. Una distribución uniforme acredita el balanceo, aunque la capacidad quede limitada por Core, VOD, el WAF o el generador. Un 429 en el borde y un 200 parcial por una dependencia se contabilizan por separado. El resultado describe los niveles medidos y el equipo utilizado.

### Retirar y reincorporar una réplica

En una ventana distinta de la serie k6, iniciar dos réplicas, enviar doce lecturas válidas con identificadores únicos y contar cuántas atendió cada una. En el anfitrión de la práctica, `docker stop streaming-local-gateway-2-1` retira la réplica secundaria. Seguir consultando Explorar, anotar fallos y tiempos relativos a la retirada y comprobar en el log de `gateway` que atendió las respuestas completas. Ejecutar `docker start streaming-local-gateway-2-1` aun si falló la prueba, esperar dos intervalos de salud y repetir diez lecturas. Antes de iniciar otra serie, comprobar la atribución a ambas instancias.

## Resultados de A1

Se ejecutaron 24 corridas con k6 2.4.0 sobre `a17b4fd`. WSL generó la carga desde el anfitrión Docker (8 CPU y 7,70 GiB compartidos). Se usó el origen HTTPS de la LAN con el WAF activo y el conjunto público vacío de emisiones y grabaciones. La guía conserva los [datos por corrida](resultados/runs.csv), el [resumen por nivel](resultados/levels.csv) y la [curva de latencia](resultados/latencia.png).

| Operación | Observación |
| --- | --- |
| Paridad nominal P3/P4 | Con el Gateway compilado desde `c2d9de6`, sus reglas de Caddy y el WAF en contenedores temporales frente a los mismos proveedores, ambas versiones devolvieron siete categorías, Discovery disponible y ninguna grabación en Explorar, con `partial=false`. |
| Capacidad dentro de p95 ≤500 ms y errores <1 % | A 5 VU, la mediana fue 9,40 respuestas válidas/s con una réplica y 9,42 con dos. La diferencia observada fue +0,17 %. La serie queda por debajo de la meta de +15 %. |
| Reparto y deterioro | En las doce corridas de dos réplicas, la primera atendió entre el 49,57 % y el 50,43 %. A 10 VU las seis corridas superaron el 45 % de errores de contenido, aunque el servidor mantuvo HTTP 200. Es compatible con la cuota por cliente de Discovery (600 lecturas por minuto). El generador y el despliegue compartieron máquina. |
| Retirada controlada | En `71b0bac`, antes del último ajuste de acceso de Caddy, se contaron 6/6 lecturas por réplica. Al detener la secundaria, la primaria atendió las 14 solicitudes de la ventana de 4,56 s. Tras reincorporarla, cada réplica atendió cinco lecturas. |
| Reverse Proxy y TLS | En `a17b4fd`, desde el anfitrión, Catálogo y Explorar dieron 200 con los datos esperados. Las cuatro rutas históricas devolvieron 404 con el marcador de Caddy. La página y las consultas válidas anunciaron HSTS. El cliente rechazó una conexión sin la CA confiable. Docker mostró los seis puertos de proveedores sin publicar. |
| WAF | Un método HTTP fuera de la lista permitida devolvió 403 con `REQUEST_BLOCKED`. El relay registró una publicación del mismo requestId. Falta cotejar ese ID desde una sesión ADMIN y completar con C5 el conjunto de aceptación del WAF en la integración final. |

### Resultado desde otro Windows

El 8 de diciembre de 2026 a las 17:58 (UTC−5), el comprobador de la LAN ensayó el despliegue `a17b4fd` con la CA pública del perfil. El registro del WAF corroboró las seis solicitudes y sus códigos de la [primera corrida](resultados/lan/resultado-lan-8321168004274aa7861ddf432dc6faad.json).

| Control | Resultado |
| --- | --- |
| Consultas públicas | 2/2 con HTTP 200. Catálogo incluyó `categories`. Explorar devolvió Discovery disponible, VOD disponible o vacío, el ID enviado y `meta.partial=false`. |
| Rutas reservadas o desconocidas | 4/4 con HTTP 404 y el marcador `requestId=proxy` que comprueba el script. |
| Acceso TCP directo al anfitrión | 1/6 conexiones establecidas. El 8080 correspondió a NI Application Web Server en Windows. Docker confirmó que el 8080 de Streaming carecía de publicación al anfitrión. Esta corrida devolvió código de salida 1. |

La [repetición de las 18:25 (UTC−5)](resultados/lan/resultado-lan-af61cd84f8ae401a886cc93375ff64a1.json) obtuvo **2/2, 4/4 y 0/6**, con salida 0. Para esa corrida se aisló temporalmente el 8080 del servicio de NI solo para el segundo PC. La regla se retiró al terminar. El registro del WAF corroboró las seis solicitudes HTTPS. Streaming estaba saludable y Docker seguía sin publicar sus puertos. El 0/6 corresponde a ese cliente y a esas condiciones.

Para la entrega global, los responsables deben repetir sus casos sobre el SHA que integre A2, B3, B4, C5 y C6.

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

La carpeta incluye `Comprobar-LAN.ps1`. Desde un segundo Windows, copiar el comprobador y la CA pública al mismo directorio y ejecutar `.\Comprobar-LAN.ps1 -Servidor IP_DEL_SERVIDOR -Version SHA`. El JSON registra HTTP y contenido, el marcador de las reglas de Caddy y las seis conexiones TCP contra ese único servidor. Schannel verifica la cadena y el nombre con la CA entregada. La comprobación de revocación es de mejor esfuerzo porque la CA local carece de un servicio de revocación. Un fallo de TLS o de acceso al origen interrumpe la prueba antes de interpretar los puertos.

Para interoperabilidad, el profesor admite tanto exponer como consumir un servicio externo. En la opción acordada, OBS consume la ingesta RTMPS de Vault TV. C6 acredita apertura, audio y video HLS, y cierre de sesión. A1 aporta la comprobación del recorrido de reproducción. Al finalizar el ensayo local, `python3 infra/local/dev.py down` conserva los volúmenes.

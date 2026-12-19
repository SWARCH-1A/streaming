# A2 · Medir Cache-Aside en el Catálogo

El ensayo compara la lectura pública de Catálogo a través de WAF, Caddy, Gateway y Core.
Redis mantiene copias descartables y PostgreSQL conserva los datos. La meta del equipo
es reducir al menos 50 % las consultas SQL por respuesta válida durante la carga repetida.
[ADR-034](../../docs/adr/ADR-034-cache-aside-catalogo.md)

La [serie medida en el candidato de P4](resultados/README.md) reúne las corridas,
el contraste con la meta SQL, la gráfica de latencia y las pruebas de frescura y fallback.

## Preparar y ejecutar

Usar Linux o Ubuntu WSL, Python 3.12+, Docker Compose, k6 y una instalación de ensayo sin
tráfico de Catálogo concurrente. Ejecutar los comandos desde la raíz del repositorio.

```sh
python3 infra/local/dev.py init
python3 infra/local/dev.py build
python3 labs/p4-a2/catalog_bench.py series --dataset catalogo-semilla \
  --origin https://localhost:3445 --replicas 2
```

En modo LAN, sustituir el origen por el HTTPS canónico de la instalación y usar la misma CA
del perfil. El arnés cambia la opción de Core y deja la última variante habilitada para
comprobar los resultados. El comando siguiente vuelve al arranque ordinario.

```sh
CATALOG_CACHE_ENABLED=false CATALOG_METRICS_ENABLED=false python3 infra/local/dev.py up --gateway-replicas 2
```

La serie mantiene fijo el número de Gateways. Alterna una variante apagada y otra caliente.
Por cada nivel ejecuta 30 s de calentamiento, 60 s de medida y tres repeticiones. Ajustar
`--levels` después de un piloto manteniendo los demás parámetros constantes. El primer acceso
en frío se mide aparte tras dejar vencer la entrada. Los contadores deben acreditar un miss
y una consulta SQL para esa petición. El arnés conserva las muestras incongruentes y las
excluye de la comparación.

## Leer la evidencia

- `catalog.json` contiene el fixture público usado para comprobar versión, orden, IDs,
  nombres y valores activos en cada respuesta. `series.json` identifica el entorno y la
  huella del fixture.
- `runs.csv` conserva cada repetición, latencias, solicitudes válidas, errores y deltas de
  contadores. Cada carpeta conserva las medidas de k6 y recursos del ensayo.
- `levels.csv` contiene mediana y rango de p95, RPS válidas, tasa de hits y mediana de
  consultas SQL por respuesta válida.
- `comparison.json` compara las repeticiones emparejadas. Se cuenta tanto la lectura de
  snapshot como la consulta de versión de la sincronización durante la ventana de medida.

La telemetría del ensayo escucha solo en loopback del contenedor Core, optativa y sin
publicación de puertos. El recolector la lee mediante Docker. Las métricas no incluyen
cuerpos de respuesta, credenciales ni IDs de usuario. Cortar la prueba si otro cliente
genera tráfico de Catálogo o cambia el conjunto de datos.

```sh
python3 labs/p4-a2/catalog_bench.py plot test-results/p4-a2/<serie>
```

Instalar Matplotlib en el entorno de Python que genera la gráfica. La latencia mide la
petición HTTP completa. Una caída de lecturas SQL puede coexistir con una p95 similar.

## Separar el balanceo y el efecto de caché

La comparación de una y dos instancias para Explorar sigue en
[el arnés de A1](../p4-a1/README.md). Ejecutarla con `CATALOG_CACHE_ENABLED=false`,
validando contenido completo y conservando el mismo perímetro y datos. La comparación
de Catálogo usa topología fija. Para ambas series, declarar si el generador comparte
anfitrión y registrar recursos y límites de la instalación.

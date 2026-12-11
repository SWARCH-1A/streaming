# ADR-034 · Cache-Aside para el Catálogo público

- Estado de la decisión: propuesta para revisión de A2.
- Fecha: 2026-12-10.
- Responsable: Core / Taxonomía.
- Alcance: SPEC-06, SPEC-24 y RNF-011, RNF-025, RNF-027 y RNF-041. Perfil integrado de P4.

## Contexto

Cada lectura pública del Catálogo ejecuta una consulta SQL que devuelve una instantánea consistente de
`catalogVersion`, categorías y etiquetas. En periodos con lecturas repetidas y pocos cambios, Core
puede reutilizar esa instantánea. PostgreSQL conserva la versión y los valores del Catálogo. El WAF,
Caddy y el API Gateway mantienen el recorrido público descrito en ADR-033.

## Decisión

Core aplica Cache-Aside a `GET /api/taxonomy` en un Redis dedicado. Un acierto reutiliza la instantánea
completa. Ante un miss o una caché indisponible, la API usa la consulta SQL existente. El contenido,
el orden y la cabecera `Cache-Control: no-cache` conservan el contrato público. Las selecciones
transaccionales y la resolución de referencias a valores inactivos siguen usando sus interfaces SQL.

La entrada tiene un TTL inicial de cinco segundos. Los aciertos conservan su vencimiento. PostgreSQL
notifica los cambios de versión al confirmarse la transacción. Core invalida la entrada mediante un
marcador monotónico que también impide reinsertar un snapshot anterior después de la invalidación.
Cuando se pierde la sincronización, Core sirve desde SQL hasta recuperar una versión válida. La
invalidación es asíncrona y su demora se mide desde el commit hasta la disponibilidad de la versión
nueva por la API.

El perfil usa TLS con CA y nombre verificados, una red privada y una identidad de Core limitada a las
claves y operaciones de esta caché. Redis contiene datos descartables. Core conserva su disponibilidad
cuando Redis se detiene. La opción `CATALOG_CACHE_ENABLED` permite medir y operar con la caché apagada.

## Opciones consideradas

| Opción | Consecuencia |
| --- | --- |
| Catálogo SQL directo | Conserva la ruta de referencia y permite medir el trabajo repetido. |
| Caché en la memoria de Core | Evita una conexión a Redis y requiere coordinar la invalidación al replicar Core. |
| Cache-Aside en Redis dedicado | Comparte la instantánea entre procesos de Core. Añade un salto TLS y requiere gestionar invalidación, tiempos de espera e identidad. |

## Verificación y revisión

Comparar con k6 la ruta pública bajo la misma versión del Catálogo, topología y carga. Contar las
consultas SQL atribuibles por respuesta válida y contrastar la meta interna de reducción de al menos
50 %. Medir por separado primera lectura, carga estable, frescura y fallback. Registrar la latencia y
los fallos aunque se alcance la meta SQL. La prueba de Explorar de A1 conserva la caché apagada al
variar el número de Gateways.

A1 revisa la comparación, B4 la confianza y segmentación y C5 las relaciones en Layered.
La regresión final de Seguridad se registra sobre el commit integrado de P4.

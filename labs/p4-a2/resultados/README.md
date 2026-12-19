# Resultados de A2 · Cache-Aside del Catálogo

El 10 de diciembre de 2026 se ensayó el commit `69f9da527f0e2793a1b056323a307dab9bfcd0c4`.
WSL ejecutó k6 2.4.0 en el mismo anfitrión que Docker (8 CPU y 7,70 GiB disponibles para
Docker). El cliente verificó la CA del despliegue y consultó Catálogo por WAF, Caddy,
dos réplicas de Gateway y Core. El catálogo de semilla conservó su versión y su huella
durante toda la serie. La configuración y la activación se describen en el
[manual de ensayo](../README.md).

## Lecturas, carga y latencia

Se midieron 12 corridas de carga, con 30 s de calentamiento y 60 s de medición.
Por cada combinación de carga y estado de la caché hubo tres repeticiones. El orden
se alternó y cada usuario esperó 500 ms entre respuestas. Se midieron aparte tres
primeras lecturas en frío, después de que venciera la entrada.

| Usuarios virtuales | SQL por respuesta apagada → caliente | Reducción SQL | Aciertos en caliente | Respuestas válidas/s apagada → caliente | p95 HTTP apagada → caliente |
| --- | --- | --- | --- | --- | --- |
| 1 | 1,000 → 0,103 | 89,66 % | 89,66 % | 1,929 → 1,924 | 27,93 → 28,31 ms |
| 5 | 1,000 → 0,021 | 97,92 % | 97,92 % | 9,570 → 9,565 | 34,23 → 34,46 ms |

Las medianas superaron la meta de reducir 50 % las consultas SQL por respuesta válida.
Las 4.149 respuestas medidas, incluidas las tres lecturas en frío, coincidieron con
la versión, el orden y el contenido del fixture. Cada lectura en frío registró una
consulta SQL y un miss. Durante las ventanas de carga, el contador de consultas SQL
auxiliares de sincronización quedó en cero. El código incluye esas consultas en la
fórmula cuando ocurren en una ventana.

La p95 cambió menos de 0,4 ms en ambas medianas. El salto a Redis y el recorrido
HTTPS siguen dentro de la latencia observada. El ensayo describe dos niveles de
carga con ritmos limitados por el cliente. El generador y el despliegue compartieron
recursos, y las pruebas Java de Core todavía se cerraban durante la primera ventana.
La comparación SQL usa los contadores del Core del despliegue de k6.

- [Configuración y huella](serie.json) · [fixture de Catálogo](catalog.json)
- [Corridas](runs.csv) · [medianas y rangos](levels.csv) · [comparación SQL](comparison.json)
- [Muestras de recursos](recursos.csv) · [resumen por instancia y del despliegue](recursos-resumen.csv) · [curva de p95](latencia.png)

## Consistencia y disponibilidad

La prueba con PostgreSQL y Redis verificó que un cambio se notifica después del commit,
que un rollback conserva la versión y que una lectura anterior no repuebla Redis tras
la invalidación. En el despliegue integrado, al detener el Redis de la caché, Core
mantuvo el contenido público con una consulta SQL. La respuesta tardó 50,88 ms en esa
medición. Al reiniciar Redis, Core volvió a obtener aciertos. En tres cambios del
catálogo de un despliegue desechable, la API de Core sirvió cada nueva versión en la
primera lectura. La observación quedó entre 226 y 262 ms desde el commit, incluido el
tiempo del cliente de prueba.
[Disponibilidad](disponibilidad.json) · [medición de frescura](frescura.json)

Redis de Catálogo permaneció en su red privada y sin puerto publicado. El ensayo
comprobó el rechazo de conexiones sin la CA de confianza, sin credenciales o con
credenciales incorrectas, y el rechazo de una clave ajena al catálogo. B4 tiene a cargo
la revisión cruzada del aislamiento de la caché. La regresión sobre el commit final
del grupo se registra en
[STREAMING-43](https://plane.ivant.dev/sw-architecture-2026-2/projects/af8b99f4-40c1-4e2f-bb10-0888eed885db/issues/030ac90d-dfd3-493a-a3dd-41dcb466170b).

## Compatibilidad de Explorar

Con la caché apagada, se ejecutó un piloto en el mismo commit con una y dos réplicas.
Cada variante atendió las 92 solicitudes con `meta.partial=false` y el contenido del
fixture. Con dos réplicas, el reparto fue de 12/11 solicitudes a 1 usuario virtual y
34/35 a 3. Las ventanas fueron de 3 s de calentamiento y 12 s de medición, con una
repetición por caso. Para capacidad se conserva la serie de 24 corridas de A1 sobre su
propio commit, con una mejora observada de 0,17 % frente a la meta de 15 %.
[Piloto de Explorar](explorar-piloto.csv) · [Serie de A1](../../p4-a1/README.md#resultados-de-a1)

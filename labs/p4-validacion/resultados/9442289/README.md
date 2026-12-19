# Ensayos de Vault TV P4 en PC1

Se ejecutaron el **11 de diciembre de 2026** en el checkout Linux de `develop` fijado en `94422891b3e72551b285f29e2c3c8363b5875cbd`. Cada laboratorio usó un proyecto Docker de ensayo con su propio estado. A2, B3 y B4 corrieron en ventanas sucesivas. [Commit](https://github.com/SWARCH-1A/streaming/commit/94422891b3e72551b285f29e2c3c8363b5875cbd) · [Registro de ejecución en UTC](ejecucion.tsv)

## A2 · Cache-Aside de Catálogo

Se usaron dos Gateways y k6 2.4.0 en el mismo PC1. La serie alternó caché apagada y caliente en tres repeticiones por nivel. Cada corrida de carga incluyó 30 s de calentamiento y 60 s de medición. También se midieron tres primeras lecturas tras el vencimiento de la entrada.

| Usuarios virtuales | SQL por respuesta apagada → caliente | Reducción de SQL | p95 HTTP apagada → caliente |
| --- | --- | --- | --- |
| 1 | 1,000 → 0,103 | 89,66 % | 27,16 → 28,74 ms |
| 5 | 1,000 → 0,021 | 97,93 % | 41,59 → 35,11 ms |

Pasaron **4.155 de 4.155** verificaciones de contenido. Las 15 mediciones fueron congruentes y ambas cargas superaron la meta de reducir 50 % las consultas SQL por respuesta válida. Cada lectura en frío registró un miss y una consulta SQL. Al detener Redis se obtuvo el mismo Catálogo desde PostgreSQL y, tras recuperarlo, volvió a observarse un hit. [Comparación](A2/catalogo-20261211T070104Z-8732a734ec81/comparison.json) · [Corridas](A2/catalogo-20261211T070104Z-8732a734ec81/runs.csv) · [Medianas y rangos](A2/catalogo-20261211T070104Z-8732a734ec81/levels.csv) · [Fallback](A2/redis-fallback.json)

En el control de frescura, las tres actualizaciones confirmadas fueron visibles en la primera lectura posterior al commit. El rollback conservó el contenido y la versión. Redis aceptó el acceso de Core a la clave de Catálogo y rechazó las conexiones sin la CA de confianza, el acceso anónimo, la contraseña incorrecta y la lectura fuera de la ACL. Solo Core y el Redis de Catálogo compartían la red privada. [Frescura, TLS y ACL](A2/frescura-y-acl.json)

## B3 · Reserva fría de Web SSR

| Ronda | Tiempo hasta recuperar HTML y sesión | Páginas fallidas durante el cambio |
| --- | --- | --- |
| 1 | 6,207 s | 3 |
| 2 | 6,254 s | 3 |
| 3 | 6,813 s | 3 |

Las tres rondas cumplieron el límite de 60 s. Cada una partió con la reserva detenida, recuperó páginas con la misma sesión y retornó a la primaria. Se mantuvo la huella de Catálogo y se registraron 13 aciertos de caché. Los controles comprobaron el rechazo del selector inválido y que una reserva con identidad TLS incorrecta quedara fuera del servicio. [Evidencia B3](B3/p4-b3-4cc32160e21d/evidence.json)

## B4 · Service Discovery con Consul

| Ronda | Retirada tras parar Gateway | Primera lectura tras recuperar salud | Retirada del registro | Primera lectura tras reinscripción saludable |
| --- | --- | --- | --- | --- |
| 1 | 1,538 s | 0,807 s | 0,540 s | 2,094 s |
| 2 | 2,863 s | 1,184 s | 3,290 s | 2,204 s |
| 3 | 3,529 s | 0,802 s | 1,978 s | 1,910 s |

El reintento cumplió el límite de 15 s en las cuatro transiciones de cada ronda, con el mismo contenedor SSR. Durante cada detección por parada se observaron dos lecturas internas fallidas. Al detener Consul, la lista expiró a los 15,109 s desde la última verificación. Se comprobó que el resolvedor rechazara lecturas sin instancias sanas y que los controles de identidad TLS y permisos se aplicaran. Consul estuvo en su red privada y sin puerto publicado. La reserva fría combinada recuperó páginas y sesión en 8,601 s, descubrió los dos Gateways y retornó a la primaria. [Evidencia B4](B4/p4-b4-96fdd6f1a066/evidence.json)

El primer intento completó dos rondas antes de que fallara la comprobación del `requestId` del Gateway en la tercera. El reintento utilizó el arnés del mismo commit con `--keep` para poder inspeccionar el estado antes de limpiarlo. [Incidencia y resultado parcial](B4/p4-b4-29cb74fc53d6/incidencia-del-arnes.json) · [Rondas iniciales](B4/p4-b4-29cb74fc53d6/partial.json)

El lanzador `dev.py up --service-discovery` arrancó el perfil integrado. Se validaron ocho páginas por HTTPS con HSTS y se correlacionaron lecturas de SSR con los dos Gateways. [Arranque con el lanzador](B4/arranque-dev.json)


## A1 · Validación del kit en PC1

El ensayo local usó el mismo SHA, la CA del proyecto y el recorrido HTTPS con Consul habilitado. A 3 solicitudes/s durante 8 s se obtuvieron 25 respuestas completas en cada variante y cero iteraciones descartadas. Con una réplica se correlacionaron 25 solicitudes con `gateway`. Con dos, se correlacionaron 12 con `gateway` y 13 con `gateway-2`. Se verificaron el muestreo de recursos, la recolección por `requestId` y la sintaxis de los scripts para Windows PowerShell 5.1. [Comprobación local del kit](validacion-kit-a1.json)

El kit configura un perfil separado en el PC1 de cada revisor. [Kit para ambas máquinas](../../../p4-a1/k6-lan/) La comparación de capacidad a 8 y 12 solicitudes/s, la confirmación del límite de Discovery y la regresión de Reverse Proxy desde PC2 corresponden a la siguiente ventana de pruebas.

[Descargar expediente completo de PC1](pc1-9442289.zip)

El kit publicado se volvió a ejecutar en PC1 sobre `9442289`. Registró 25/25 pantallas completas por variante y repartió 12 y 13 con dos Gateways. [Validación del kit publicado](validacion-kit-publicado.json)

# Core / Catálogo

Catálogo usa Spring/JDBC, PostgreSQL y Flyway dentro de Core. Comparte su build, base,
configuración, credenciales y puerto. `GET /api/taxonomy` es público y devuelve
`catalogVersion`, `categories` y `tags`; cada valor contiene `id`, `name`, `active` y solo se listan activos.

Definición: [SPEC-06](../../../../../../../../docs/spec-p1/spec_06_tax.md),
[contratos](../../../../../../../../docs/contratos_modelo_datos.md) y
[ADR-006 (propuesta)](../../../../../../../../docs/adr/ADR-006-taxonomia-en-core.md).

`application/CatalogValues` publica lookup local con tombstones y validación local. Sus locks
solo duran la transacción Core y no se extienden a Streaming. `CatalogContexts` y
`CatalogSelections` resuelven/validan valores tipados con versión de una misma sentencia SQL.
Canales consume esas interfaces para `owner-context`; `catalog-values` pertenece a Taxonomía.
Streaming conserva asociaciones/labels en su SQL, sin FK ni transacciones entre bases.
Se deduplican tags antes del máximo de cinco; omitidos se preservan en el consumidor.

V3 crea `taxonomy.categories`, `taxonomy.tags`, `taxonomy.catalog_state`, `taxonomy.public_categories`
y `taxonomy.public_tags`. Las vistas publican columnas explícitas, incluyendo valores inactivos;
V4 agrega `taxonomy.value_ids`, reserva única e inmutable de ID/tipo mediante triggers transaccionales.
Impide duplicados entre las dos tablas sin imponer prefijos ni modificar V3/catalogVersion; si ya
hay una colisión, la migración se revierte y requiere reconciliación revisada. El registro es interno;
los consumidores locales usan interfaces/vistas revisadas, nunca escrituras sobre tablas del módulo.
Nuevos valores o bajas lógicas se incorporan mediante migraciones SQL controladas, sin API CRUD.
La lectura de origen usa una consulta SQL para versión y listas. La API conserva
`Cache-Control: no-cache` y carece de ETag. En P4 la opción `CATALOG_CACHE_ENABLED`
activa Cache-Aside sobre la instantánea pública con Redis privado. Las lecturas internas
de selecciones y tombstones usan SQL. PostgreSQL notifica un cambio confirmado y Core
sincroniza la versión antes de reactivar una conexión Redis. Si Redis deja de responder,
la API vuelve a la instantánea SQL. Véase [ADR-034](../../../../../../../../docs/adr/ADR-034-cache-aside-catalogo.md).

Pruebas en `src/test/java/streaming/core/taxonomy`; ejecución desde la raíz con
`./infra/local/test-core.ps1`. La asociación de metadatos y filtros Discovery siguen perteneciendo
a sus módulos; esta implementación no incluye esas funciones, Web ni accesibilidad.

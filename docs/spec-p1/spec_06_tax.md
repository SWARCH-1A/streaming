# SPEC-06 Catálogo de categorías y etiquetas P1

> Perfil de la primera entrega. Para P2 rigen el [alcance vigente](../alcance_p2.md),
> las [SPEC P2](../spec-p2/README.md) y [ADR-015](../adr/ADR-015-arquitectura-p2.md).
> Este documento conserva los contratos y la aceptación de P1. El incremento P4 de la lectura pública
> de Catálogo se recoge en el diseño técnico.


- **Módulo:** taxonomy
- **Padre:** Ninguno
- **Prioridad:** P1

## 1. Contexto y problema

Las categorías y etiquetas permiten clasificar una emisión y encontrarla con filtros consistentes.
RF-066…RF-069 definen ese vocabulario controlado. Streaming usa sus valores para describir las
emisiones y Discovery para consultarlas.

## 2. Definición del componente

Taxonomy es el módulo Core que ofrece las categorías y etiquetas activas. Su semilla se define
completa en el catálogo local. También publica las reglas de selección que necesitan Streaming
y Discovery.

## 3. Historia de usuario

Como streamer, quiero escoger una categoría y etiquetas reconocibles para mi emisión; como espectador, quiero explorar emisiones en directo con esos criterios.

## 4. Alcance

### Dentro de P1

- Semilla de categorías: Conversación, Videojuegos, Música, Arte, Educación, Ciencia y tecnología, Deportes.

- Semilla de etiquetas: Español, Inglés, Educativo, Competitivo, Casual, Principiantes, Programación, IRL.

- Una categoría activa y entre cero y cinco etiquetas activas por emisión; los IDs seleccionados provienen del catálogo controlado.

- Incorporar valores controlados nuevos en la configuración/datos del backend y devolverlos por la API sin cambiar ni reconstruir el código fuente del cliente; no se incluye UI CRUD de catálogo en P1.

- Consulta de streams LIVE por categoría/etiqueta. Cambios de metadatos hechos durante la emisión se reflejan en la consulta.

### Fuera de P1

- Subtítulos, CRUD de categorías/etiquetas por usuarios o administradores, vocabulario libre, selección simultánea de varios tags en una consulta, taxonomía de VOD y ranking personalizado.

### Supuestos acordados

- La semilla es estática/controlada en P1 y es compartida por todos los consumidores.

- Emisiones es autoridad de las asociaciones de categoría/etiquetas de StreamConfig; Taxonomía administra definiciones/vocabulario y expone IDs/valores.

## 5. Requisitos funcionales

- **RF-066:** asociar cada emisión con exactamente una categoría activa del catálogo.

- **RF-067:** asociar cero a cinco etiquetas activas, sin duplicados.

- **RF-068:** consultar emisiones LIVE por categoría.

- **RF-069:** consultar emisiones LIVE por etiqueta.

## 6. Criterios de aceptación

- **CA-01:** un cliente obtiene las siete categorías y ocho etiquetas semilla con identificadores estables para el entorno.

- **CA-02:** se rechaza categoría ausente/inactiva, etiqueta inexistente/inactiva y más de cinco etiquetas; cero etiquetas es válido.

- **CA-03:** una sesión tiene exactamente una categoría; repetir la misma etiqueta no duplica la asociación.

- **CA-04:** dado un fixture con streams LIVE coincidentes/no coincidentes, consulta por categoría devuelve exactamente los coincidentes y excluye OFFLINE, RECONNECTING y ENDED; consulta por etiqueta devuelve exactamente sesiones que contienen esa etiqueta. Etiquetas diferentes no se confunden por subcadenas.

- **CA-05:** tras confirmar una edición válida durante LIVE, la siguiente lectura pública muestra los valores nuevos; una edición inválida conserva la asociación previa.

- **CA-06:** al agregar una categoría/tag controlado del lado servidor y publicar una nueva versión de catálogo, un cliente sin cambio de código fuente obtiene el valor; no existe operación P1 de alta/edición de usuarios o administradores.
- **CA-07:** al desactivar un valor ya usado por una StreamConfig, desaparece de la lista activa y no se puede elegir en una nueva configuración/edición explícita, pero el ID y último label persisten como tombstone y Discovery reconstruye/muestra metadata existente sin perder el nombre.

## 7. Diseño técnico y datos

Implementación Core: Spring/JDBC/Flyway existentes; V3 incorpora semilla, versión automática,
protección de IDs y tombstones sin modificar V1/V2. V4 agrega unicidad global por ID/tipo sin alterar
V3 ni los datos/versiones existentes; una colisión previa impide migrar sin reparación automática.
La lectura de PostgreSQL usa un snapshot SQL único, orden NFKC/minúsculas
e ID, `Cache-Control: no-cache`, sin ETag. [ADR-006](../adr/ADR-006-taxonomia-en-core.md)
propone las decisiones de persistencia y seguridad para revisión del equipo.

Catálogo es módulo Core, SQL con IDs/labels/activo/catalogVersion, API pública GET /api/taxonomy e interfaz local CatalogValues.find para tombstones. Catálogo escribe vocabulario Core; Streaming escribe asociaciones en su SQL privado usando validación tipada y snapshots de labels. No hay FK entre bases. Desactivar no borra IDs/labels referenciados; IDs enviados explícitamente deben estar activos, omitidos se preservan. Añadir datos servidor no requiere rebuild de Web. Catálogo no tiene proceso/DB propio. Publica contexto privado y resolución de tombstones para Streaming mediante Core.

### Incremento P4

`GET /api/taxonomy` conserva su respuesta con Cache-Aside activado o apagado. La instantánea
publicada contiene una versión y listas ordenadas correspondientes a una misma lectura de origen.
Core usa PostgreSQL ante un miss o fallo de Redis. Un cambio confirmado invalida la instantánea
anterior. El TTL inicial es de cinco segundos y los aciertos no renuevan la expiración. La verificación
cubre paridad, caducidad, actualización confirmada, rollback, una lectura concurrente anterior y
recuperación de Redis. La comparación de rendimiento usa consultas SQL por respuesta válida.
Véase [ADR-034](../adr/ADR-034-cache-aside-catalogo.md).

## 8. Dependencias y contratos de integración

Streaming solicita a Core la validación de los IDs enviados: deben estar activos y corresponder
al tipo correcto. Los campos omitidos conservan sus asociaciones y el último nombre guardado.
Discovery combina el catálogo local con la proyección Streaming mediante consultas SQL revisadas.

Web obtiene las opciones por API, sin mantener otra lista fija de etiquetas. Si SQL o Core fallan,
se comunica el error; Taxonomy comparte la disponibilidad del proceso Core.

## 9. Decisiones y preguntas abiertas

**Acordado:** semilla listada arriba, una categoría, cero a cinco tags por stream, filtros solo para transmisiones reproducibles LIVE, sin subtítulos P1; el contrato permite sumar valores en backend sin reconstruir el cliente. P1 acepta un categoryId y un tagId como máximo por consulta; cuando ambos se especifican se combinan con AND. Seleccionar varios tags simultáneamente queda fuera de P1.

## 10. Verificación

Pruebas del proveedor: `infra/local/test-core.ps1`, Java 25/PostgreSQL 18 en Docker; incluyen HTTPS
privado, permisos de credenciales por ruta/puerto público, sesión revocada/owner, IDs tipados y
disjuntos bajo concurrencia, actualización V3→V4, campos omitidos, tombstones y
fallo SQL correlacionado. El contrato con Rust se comprueba con el runner de
[tests/contracts](../../tests/contracts/README.md); persistencia con el smoke allí documentado.
Esto no cierra SPEC-06: Streaming debe demostrar asociaciones/edición LIVE (CA-02/03/05/07),
Discovery filtros exactos/AND/PLAYABLE y frescura (CA-04/05/07), y Web opciones nuevas sin rebuild
y accesibilidad (CA-06/SPEC-08). SPEC-08 requiere verificar los recorridos Web integrados.

Semilla siete categorías/ocho tags; 0/5/6 tags, categorías ausentes/inactivas y dedupe; filtros PLAYABLE exactos y AND, edición LIVE y tombstones; nueva opción servidor sin rebuild Web. Revisar propiedad local de Catálogo y contrato Core–Streaming, sin FK entre bases ni servicio Taxonomy separado.

## 11. Esfuerzo, riesgos y consecuencias

**Esfuerzo:** S/M. Debemos evitar listas duplicadas en el código, IDs que cambien entre lecturas
y filtros cuyos resultados no coincidan con los metadatos editados.

La administración dinámica del catálogo, los subtítulos y la indexación VOD quedan fuera de P1.

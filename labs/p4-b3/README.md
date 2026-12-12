# B3 · Recuperación de Web SSR

El ensayo usa la entrada HTTPS de A1 y mide una reserva inicialmente detenida. Caddy
entrega las páginas al Gateway. Ambos Gateways seleccionan el destino SSR y Web
conserva sus consultas privadas por `gateway-api`. La sesión reside en Core y cada
instancia SSR valida la misma cookie cuando atiende la página.

[Sección de Reliability y resultados medidos](resultados/README.md)

## Preparar y ejecutar

Desde el checkout de B3 en Linux o Ubuntu WSL, con Docker Compose, Python 3.12 y
OpenSSL disponibles:

```sh
python3 labs/p4-b3/exercise.py
```

El programa prepara un proyecto desechable, su CA y sus volúmenes. Instala imágenes
faltantes y compila las unidades desde ese checkout antes de iniciar la medición.
`--prepare-only` prepara las dependencias sin iniciar los servicios. `--keep` conserva
el proyecto generado para una inspección local. El programa imprime el identificador
del proyecto y la ubicación de su estado. La evidencia depurada queda bajo
`test-results/p4-b3`. La configuración privada y los diagnósticos quedan en WSL.

## Conmutación y retorno supervisado

El perfil `cold-spare` prepara `web-spare` con la imagen de `web`. El controlador
sondea `/readyz` por TLS privado. Después de dos fallos consecutivos, toma el bloqueo
del operador, inicia la reserva y comprueba el renderizado antes de cambiar `active`.
Los valores son `primary` y `spare`. El directorio que los Gateways montan en modo
de lectura debe mantenerse para que ambos vean el reemplazo atómico del archivo.
La reserva tiene un máximo de 45 s desde la detección para quedar lista.

El operador vuelve a la principal al comprobar que renderiza de nuevo. El laboratorio
valida después Explorar y el perfil autenticado por el mismo origen y recién entonces
detiene la reserva. Un error en esa comprobación revierte el selector a la reserva.
Las acciones todavía en curso conservan su tratamiento ordinario del Gateway.

Para B4, ambos SSR usan el mismo alias `https://gateway-api:8097` desde la red `presentation`
y la CA del perfil. El nombre con que Gateway comprueba el certificado de la reserva
es `web-spare`. Para A1, los dos Gateways comparten el selector y la atribución de
las páginas queda registrada como `ssrTarget`, junto al `requestId`.

## Criterios

Acreditar tres recuperaciones de HTML en ≤60 s desde el primer fallo de una página.
El perfil autenticado debe conservar la sesión, la composición de Explorar debe
aparecer en los registros y una segunda muestra debe proceder de la reserva.
El ensayo registra por separado el tiempo de detección, arranque, disponibilidad,
conmutación y devolución del HTML. También prueba un certificado cuyo nombre no
coincide, un selector inválido y el retorno supervisado.

El laboratorio inicializa el Redis de Catálogo de A2 con TLS y
credenciales del proyecto desechable. Core activa la caché para este ensayo y habilita
sus contadores privados. La evidencia registra aciertos de Redis y la huella del Catálogo
antes, durante y después de la conmutación SSR. El laboratorio espera a que Core y
los proveedores de Explorar respondan antes de registrar la cuenta de prueba.

El alcance de disponibilidad es el fallo de un proceso SSR en un anfitrión.
La regresión de seguridad del commit final se recoge en
[STREAMING-43](https://plane.ivant.dev/sw-architecture-2026-2/projects/af8b99f4-40c1-4e2f-bb10-0888eed885db/issues/030ac90d-dfd3-493a-a3dd-41dcb466170b).

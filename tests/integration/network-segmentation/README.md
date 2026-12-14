# Aceptación de segmentación de red

Desde la raíz, con Python 3.12+ y Docker Compose:

```sh
python3 -m unittest discover -s infra/local -p test_network_policy.py
python3 -m unittest discover -s tests/integration/network-segmentation -p 'test_*.py'
python3 tests/integration/network-segmentation/run.py --static-only
python3 tests/integration/network-segmentation/run.py
python3 tests/integration/network-segmentation/run.py --upgrade
python3 tests/integration/network-segmentation/run.py --p4 --static-only
python3 tests/integration/network-segmentation/run.py --p4
python3 tests/integration/network-segmentation/smoke.py
# Solo si todas las imágenes locales corresponden a este checkout:
python3 tests/integration/network-segmentation/smoke.py --skip-build
```

El fixture reserva los bloques privados libres que necesite para sus bridges auxiliares y deja en marcha la instalación local.

Las dos primeras verificaciones resuelven los Compose reales con secretos ficticios y no
requieren daemon. Rechazan conexiones extra de almacenes, puertos publicados inesperados,
red de host, contenedores privilegiados, pérdida de redes internas y acceso amplio a Auditor.

`run.py` copia las conexiones/IPAM del modelo completo, incluido el perfil `tools`, a un proyecto
aleatorio de 31 contenedores y 20 bridges. Los 17 bridges auxiliares se asignan a subredes /28
tomadas de tantos bloques privados /24 libres como hagan falta. Sustituye procesos por listeners TCP Python 3.13 Alpine
en sus puertos reales, sin credenciales ni volúmenes de instalación. Comprueba cada almacén desde
todos los otros servicios por DNS e IP directa, acceso de sus propietarios, dependencias API,
medios, SMTP y AMQP, exclusión del Gateway/SSR/proxy del broker, aislamiento de SSR y de los dos Caddy
respecto de los servicios de dominio (el proxy móvil tampoco alcanza a SSR, ADR-040), acceso exclusivo de Core
a la API de Auditor entre aplicaciones y aislamiento de `waf-relay` (solo broker, ADR-032). Prueba
el alias `broker`, el endpoint `broker-lb` y que los miembros RabbitMQ no sean alcanzables desde
redes de aplicación. Espera a los listeners antes de verificar los bloqueos. La ejecución imprime
los totales de conexiones permitidas y bloqueadas para el modelo vigente.
Comprueba los cuatro puertos publicados (WAF navegador y móvil, RTMPS y Mailpit) mediante puertos loopback aleatorios y elimina solo su proyecto.
Acredita la política de red con tráfico real; no acredita protocolos de aplicación, grabación ni carga.

`--p4` agrega al mismo modelo la reserva fría de Web SSR (perfil `cold-spare`, B3,
[ADR-035](../../../docs/adr/ADR-035-reserva-ssr.md)) y el registro Consul de B4
(`infra/local/compose.service-discovery.yaml`, [ADR-036](../../../docs/adr/ADR-036-descubrimiento-gateway-consul.md)).
Además de los casos anteriores, comprueba que `web-spare` lee de los Gateways y que estos la
alcanzan en 3443. Comprueba que `web`, `web-spare`, el aprovisionador y el registrador llegan a
Consul en 8501 y que Consul llega a `/healthz` de ambos Gateways en 8097. También comprueba que
ningún servicio fuera de la red `discovery` (dominios, almacenes, broker, Caddy, WAF, relay ni
Auditor) llega a Consul por DNS o IP. Verifica además que Consul y sus dos trabajos no alcanzan
dominios, broker, Caddy, Auditor ni SMTP y que `web-spare` conserva los mismos bloqueos que `web`.
`proxy-mobile` tampoco alcanza a `web-spare`. Los puertos publicados siguen siendo cuatro. `--p4` no se combina con `--upgrade`, que verifica la
migración de P3 del modelo base.

`--upgrade` inicia primero esos mismos fixtures en la antigua red única y aplica después
la segmentación con `up`, sin `down` previo. Comprueba la reutilización de la subred e IP
fijas de la zona API y vuelve a verificar los mismos accesos y bloqueos, incluidos los miembros
privados del clúster y su balanceador.

`smoke.py` construye las imágenes desde el checkout, inicializa certificados/CA y credenciales
nuevos y arranca el Compose completo con datos desechables, subredes privadas libres y puertos loopback
libres. Requiere OpenSSL y la imagen JDK 25 para el inicializador. Comprueba readiness configurada,
SSR, taxonomía HTTPS, registro/login reales, consulta de auditoría 401/403 y consulta ADMIN
Core–Auditor bajo TLS. Provisiona el rol ADMIN explícitamente mediante SQL solo para su cuenta
ficticia. No usa ni modifica la instalación normal y elimina sus contenedores/redes/volúmenes al salir.
No acredita ingesta/reproducción audiovisual ni entrega SMTP/push; esos recorridos conservan
sus suites propias. La compilación conserva las cachés e imágenes locales de herramientas.

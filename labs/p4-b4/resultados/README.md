# Reliability 2 · Descubrir los Gateways saludables desde Web SSR

Web SSR arma cada página con los agregados del API Gateway. Hay dos instancias del
Gateway y cualquiera puede detenerse, retirarse o volver. Con B4, cada proceso SSR
pregunta a Consul qué instancias están sanas. Así deja de usar la que falla y empieza a
usar la que vuelve, sin reiniciarse ni cambiar su configuración.

| Elemento | Aplicación en Vault TV |
| --- | --- |
| Fuente | Una falla de una instancia del API Gateway o una acción del operador que la inscribe o la retira. |
| Estímulo | Una instancia se detiene, se retira del registro o se incorpora mientras Web SSR atiende páginas. |
| Artefacto | Web SSR principal y de reserva, su cliente de descubrimiento, Consul y el grupo `gateway-api`. |
| Entorno | Operación normal en un anfitrión, con dos Gateways, el SSR principal activo y la reserva detenida. |
| Respuesta | Consul marca cada instancia según su chequeo HTTPS. SSR actualiza su lista sin reiniciarse. Si el registro queda temporalmente inaccesible, usa la última lista hasta que vence. Un fallo de identidad o autorización invalida esa lista. |
| Medida de respuesta | ≤15 s desde la falla hasta que SSR deja de elegir la instancia. ≤15 s desde que Consul la marca sana hasta la primera lectura que atiende. Ninguna selección después de la retirada. Vigencia de 15 s ante la caída del registro. |

## Tácticas y patrón aplicados

**Monitor:** Consul comprueba `/healthz` de cada instancia por HTTPS cada 3 s, con 2 s
de espera, la CA del proyecto y el nombre TLS de la instancia.
**Retirar del servicio:** una instancia que falla el chequeo o que el operador retira sale
de la lista de SSR. **Reintroducir:** una instancia sana vuelve a la lista en el siguiente
ciclo. El **patrón Service Discovery** usa un registro de servicios, el registro por un
tercero (el registrador) y el descubrimiento del lado del cliente (cada SSR).
[ADR-036](../../../docs/adr/ADR-036-descubrimiento-gateway-consul.md)

## Despliegue probado

```mermaid
flowchart LR
  subgraph node1["node-1 · Docker Desktop (WSL2)"]
    subgraph discovery["red interna discovery"]
      consul["consul · Consul 2.1.1 · HTTPS 8501"]
      reg["discovery-registrar"]
      prov["discovery-provision (una vez)"]
    end
    web["web · Web SSR"]
    spare["web-spare · reserva detenida"]
    gw1["gateway · Go · 8097"]
    gw2["gateway-2 · Go · 8097"]
    caddy["proxy · Caddy"]
  end
  prov -- "ACL y tokens" --> consul
  reg -- "registro HTTPS" --> consul
  web -- "consulta de salud HTTPS" --> consul
  spare -- "consulta de salud HTTPS" --> consul
  consul -- "chequeo HTTPS /healthz" --> gw1
  consul -- "chequeo HTTPS /healthz" --> gw2
  web -- "lecturas de pantallas HTTPS" --> gw1
  web -- "lecturas de pantallas HTTPS" --> gw2
  caddy -- "round robin (A1)" --> gw1
  caddy -- "round robin (A1)" --> gw2
```

| Contenedor | Imagen | Redes | Puertos |
| --- | --- | --- | --- |
| `consul` | `hashicorp/consul:2.1.1` fijada por digest | `discovery` | 8501 HTTPS, sin publicar |
| `discovery-provision` | misma imagen, usuario 100 | `discovery` | ninguno |
| `discovery-registrar` | misma imagen, usuario 100, sistema de archivos de solo lectura | `discovery` | ninguno |
| `gateway`, `gateway-2` | imagen del Gateway | `gateway-ingress`, `default`, `presentation`, `discovery` | 8097, sin publicar |
| `web`, `web-spare` | imagen de Web | `presentation`, `discovery` | 3443, sin publicar |

SSR no pertenece a la zona de APIs `default`: llega a los Gateways por `presentation`
y, para las lecturas de pantallas, por `discovery`. La red `discovery` es interna y solo une esos siete contenedores. `network_policy.py`
falla si otro servicio entra o si el registro se conecta a otra red. Todo corre en un
solo anfitrión, así que el ensayo cubre fallas de procesos y contenedores, no la pérdida
del anfitrión. El servidor único de Consul es un punto de falla del registro. La vigencia
de 15 s acota su efecto. Falta confirmar con el profesor qué pidió al decir «parqueadero».

## Evidencia

El 10 de diciembre de 2026 a las 21:27 (UTC−5) se ejecutó el commit `2230745`, sin cambios
locales, en Docker Desktop desde Ubuntu WSL. Una página cuenta como completa solo si el HTML
de `/search?q=b4fixture` contiene el canal de prueba. El cliente no hidrata, así que ese
resultado solo aparece si SSR obtuvo el agregado. Un muestreador pidió esa página sin parar,
con 200 ms entre pedidos.

Tiempos en ms. La baja se mide desde el `FinishedAt` del contenedor detenido. La retirada
y el alta se miden desde el cambio del archivo del operador. Consul se observó con
consultas bloqueantes.

| Ronda | Baja: Consul | Baja: SSR | Retirada: SSR | Reincorporación: salud → 1.ª lectura | Alta: salud → 1.ª lectura |
| --- | --- | --- | --- | --- | --- |
| 1 | 1.791 | 3.230 | 1.989 | 1.752 | 336 |
| 2 | 1.788 | 1.776 | 3.393 | 1.541 | 1.737 |
| 3 | 1.490 | 2.848 | 2.127 | 990 | 718 |

En todas las rondas SSR no volvió a elegir la instancia después de retirarla. Siguió
atendiendo por `gateway`. Cada primera lectura nueva se cotejó con el log del Gateway:
mismo `requestId`, `route=explore`, `origin=internal` e `instance=gateway-2`.
En cada alta, baja, retirada y reincorporación se verificaron el mismo ID de contenedor
SSR, su hora de inicio y su contador de reinicios antes y después del cambio.

Errores transitorios observados en la baja. Antes de que SSR actualizara la lista, eligió
la instancia detenida 1, 0 y 2 veces por ronda. Esas lecturas fallaron sin respuesta.
La entrada devolvió 3, 2 y 2 páginas con error durante la baja.

| Caso de degradación | Resultado |
| --- | --- |
| Registro detenido | SSR sirvió 44 lecturas con la lista anterior. El vencimiento se observó a los 15,187 s desde la última respuesta comprobada. Las 16 lecturas posteriores recibieron 503. Tras iniciar Consul, la lista se recuperó en 10,983 s. |
| Registro con identidad incorrecta | SSR descartó la lista al detectar el fallo TLS. La detección se registró a los 3,262 s del inicio de la prueba. Las 14 lecturas posteriores recibieron 503. |
| Cero instancias sanas | Tras retirar ambas, SSR informó `empty` a los 3,175 s. Las 16 lecturas posteriores recibieron 503. |
| Gateway con certificado de otro nombre | El chequeo de Consul quedó `critical` y la instancia quedó fuera de las lecturas exitosas de SSR. |
| Credencial de SSR | Inscribir: 403. Leer `gateway-api`: 2 instancias. Leer otro servicio: 0 entradas filtradas por ACL. Token inexistente: 403. Sin token: 0 entradas. HTTP 8500: rechazado. |
| Credencial del registrador | Escribir otro servicio: 403. |

**Reserva fría.** Se repitió el procedimiento de B3 con descubrimiento. `web-spare` publicó
su primera lista con ambos Gateways y sirvió HTML con la sesión original. Leyó de
`gateway` y de `gateway-2`. Las páginas llegaron con `ssrTarget=spare`. La recuperación
tardó 8,590 s, desde la primera página fallida hasta la segunda completa desde la reserva.
Hubo 3 páginas fallidas. El retorno al principal se verificó.

**Controles.** HSTS presente y CA ajena rechazada. Consul, el registrador y los Gateways
no publican puertos. Consul solo tiene la red `discovery`. El puerto 8501 del anfitrión
no responde.

**Arranque local.** En un proyecto desechable con las imágenes del mismo commit,
`dev.py up --service-discovery` arrancó el perfil y sirvió ocho páginas con agregado
por HTTPS. Las lecturas internas se atribuyeron a los dos Gateways. `dev.py down`
retiró los contenedores y las redes del proyecto y conservó sus volúmenes.
[Evidencia del lanzador](arranque-dev.json)

## Pendientes

- Repetir la regresión de seguridad sobre el SHA integrado en
  [STREAMING-43](https://plane.ivant.dev/sw-architecture-2026-2/projects/af8b99f4-40c1-4e2f-bb10-0888eed885db/issues/030ac90d-dfd3-493a-a3dd-41dcb466170b),
  con la prueba LAN y k6 del equipo.
- Las demás lecturas SSR (sesión, VOD, Streaming) siguen usando el alias `gateway-api`.
- Confirmar la indicación del «parqueadero» para la vista de Deployment.

[Evidencia por ronda y caso](evidencia.json) · [Operación y transferencia](../README.md)

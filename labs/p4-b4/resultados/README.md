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
| Respuesta | Consul marca cada instancia según su chequeo HTTPS. SSR actualiza su lista sin reiniciarse, deja de elegir la instancia que falló y usa la que vuelve. Si el registro falla, usa la última lista hasta que vence. |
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
| `gateway`, `gateway-2` | imagen del Gateway | `gateway-ingress`, `default`, `discovery` | 8097, sin publicar |
| `web`, `web-spare` | imagen de Web | `default`, `discovery` | 3443, sin publicar |

La red `discovery` es interna y solo une esos siete contenedores. `network_policy.py`
falla si otro servicio entra o si el registro se conecta a otra red. Todo corre en un
solo anfitrión, así que el ensayo cubre fallas de procesos y contenedores, no la pérdida
del anfitrión. El servidor único de Consul es un punto de falla del registro. La vigencia
de 15 s acota su efecto. Falta confirmar con el profesor qué pidió al decir «parqueadero».

## Evidencia

El 10 de diciembre de 2026 a las 20:49 (UTC−5) se ejecutó el commit `52a1ec0`, sin cambios
locales, en Docker Desktop desde Ubuntu WSL. Una página cuenta como completa solo si el HTML
de `/search?q=b4fixture` contiene el canal de prueba. El cliente no hidrata, así que ese
resultado solo aparece si SSR obtuvo el agregado. Un muestreador pidió esa página sin parar,
con 200 ms entre pedidos.

Tiempos en ms. La baja se mide desde el `FinishedAt` del contenedor detenido. La retirada
y el alta se miden desde el cambio del archivo del operador. Consul se observó con
consultas bloqueantes.

| Ronda | Baja: Consul | Baja: SSR | Retirada: SSR | Reincorporación: salud → 1.ª lectura | Alta: salud → 1.ª lectura |
| --- | --- | --- | --- | --- | --- |
| 1 | 2.012 | 3.195 | 3.625 | 1.690 | 1.040 |
| 2 | 2.080 | 3.581 | 2.354 | 1.948 | 1.622 |
| 3 | 2.528 | 2.778 | 2.203 | 1.424 | 2.049 |

En todas las rondas SSR no volvió a elegir la instancia después de retirarla. Siguió
atendiendo por `gateway`. Cada primera lectura nueva se cotejó con el log del Gateway:
mismo `requestId`, `route=explore`, `origin=internal` e `instance=gateway-2`.

Errores transitorios observados en la baja. Antes de que SSR actualizara la lista, eligió
la instancia detenida 1, 2 y 1 veces por ronda. Esas lecturas fallaron sin respuesta. Una
página de la ronda 2 salió sin el agregado. La entrada devolvió 2, 1 y 2 páginas con
error durante la baja. La retirada, la reincorporación y el alta no tuvieron páginas
fallidas ni páginas sin agregado.

| Caso de degradación | Resultado |
| --- | --- |
| Registro detenido | SSR pasó a lista vigente sin confirmar a los 3,4 s (motivo `timeout`). Con esa lista sirvió 43 lecturas. A los 15,1 s la lista venció y 17 lecturas recibieron 503 sin tocar un Gateway. Al iniciar Consul, la lista volvió en 10,9 s. |
| Registro con identidad incorrecta | Durante el reinicio SSR registró `timeout`; después rechazó las respuestas por `tls`. La lista venció a los 14,4 s. Al restaurar el certificado volvió en 8,6 s. |
| Cero instancias sanas | Tras retirar ambas, SSR informó `empty` a los 3,4 s. Respondió 503 de inmediato en 15 lecturas y no usó la lista anterior. Volvió en 4,5 s al inscribirlas. |
| Gateway con certificado de otro nombre | El chequeo de Consul quedó `critical`. SSR no eligió esa instancia. |
| Credencial de SSR | Inscribir: 403. Leer `gateway-api`: 2 instancias. Leer otro servicio: 0 entradas filtradas por ACL. Token inexistente: 403. Sin token: 0 entradas. HTTP 8500: rechazado. |
| Credencial del registrador | Escribir otro servicio: 403. |

**Reserva fría.** Se repitió el procedimiento de B3 con descubrimiento. `web-spare` publicó
su primera lista con ambos Gateways y sirvió HTML con la sesión original. Leyó de
`gateway` y de `gateway-2`. Las páginas llegaron con `ssrTarget=spare`. La recuperación
tardó 8,64 s, desde la primera página fallida hasta la segunda completa desde la reserva.
Hubo 3 páginas fallidas. Es más que los ~6,2 s de B3 y menos que el objetivo de 60 s. En
esta corrida la detección tardó 5,6 s desde la orden de parada y la reserva quedó lista
2,3 s después. El retorno al principal se verificó.

**Controles.** HSTS presente y CA ajena rechazada. Consul, el registrador y los Gateways
no publican puertos. Consul solo tiene la red `discovery`. El puerto 8501 del anfitrión
no responde.

## Pendientes

- Activar el perfil en `infra/local/dev.py up` para el candidato integrado.
- Repetir la regresión de seguridad sobre el SHA integrado en
  [STREAMING-43](https://plane.ivant.dev/sw-architecture-2026-2/projects/af8b99f4-40c1-4e2f-bb10-0888eed885db/issues/030ac90d-dfd3-493a-a3dd-41dcb466170b),
  con la prueba LAN y k6 del equipo.
- Las demás lecturas SSR (sesión, VOD, Streaming) siguen usando el alias `gateway-api`.
- Confirmar la indicación del «parqueadero» para la vista de Deployment.

[Evidencia por ronda y caso](evidencia.json) · [Operación y transferencia](../README.md)

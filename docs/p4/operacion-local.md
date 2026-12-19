# Vault TV en local: guía del equipo

Es la misma práctica de la [guía de AWS](operacion-aws.md), pero con todo corriendo en Docker en tu computador. Sirve si AWS falla o si quieres ensayar sin gastar.

Todos los comandos se ejecutan desde la raíz del repositorio `streaming`, en la rama `deploy/cloud-2`. En Windows usa Ubuntu WSL con Docker Desktop.

## 1. Preparar y levantar (una vez)

1. Instala Git, Docker con Compose 2.24.4 o superior, Python 3.12 o superior, OpenSSL, `curl` y `jq`. Deja unos 30 GB libres para Docker.

2. Descarga el código y levanta todo:

   ```bash
   git clone --branch deploy/cloud-2 https://github.com/SWARCH-1A/streaming.git
   cd streaming
   python3 infra/local/dev.py init
   python3 infra/local/dev.py build
   python3 infra/local/dev.py up --gateway-replicas 2 --service-discovery
   python3 infra/local/dev.py status
   ```

   `init` crea la CA, los certificados y las contraseñas de tu entorno. No necesitas AWS ni llaves SSH. La primera vez, `build` tarda bastante.

   Si `up` termina con `Local Web/API did not become ready`, espera un minuto y prueba con `peticion` (sección 2). En un Mac, el primer arranque puede tardar más que la espera del script.

3. Carga los comandos cortos en cada terminal nueva:

   ```bash
   source infra/local/vault-local.sh
   echo "$VAULT_ORIGIN"
   ```

   La URL normal es `https://localhost:3445`. Si alguien configuró el modo LAN, sale el nombre de ese equipo, por ejemplo `https://macbook-pro.local:3445`. Para volver a `localhost`, usa `python3 infra/local/dev.py lan --loopback`.

## 2. Comandos cortos

- `vault_estado`: lista los contenedores y su estado.
- `peticion /api/screens/explore`: hace una petición con un ID propio.
- `trafico /api/screens/explore`: hace una petición por segundo hasta Ctrl+C.
- `quien`: dice qué Gateway atendió la última petición.
- `explorar`: dice si Explorar salió completa o parcial.
- `rabbit`: muestra los nodos vivos de RabbitMQ.

Para tumbar y levantar cualquier contenedor, usa su nombre exacto de `vault_estado`:

```bash
docker stop --timeout 1 streaming-local-gateway-2-1
docker start streaming-local-gateway-2-1
docker pause streaming-local-vod-1
docker unpause streaming-local-vod-1
```

## 3. Escenarios

Prueba un escenario a la vez y deja todo como estaba al terminar. Las salidas de ejemplo son de la prueba local del 14 de diciembre.

### Load Balancer

```bash
for i in 1 2 3 4; do peticion > /dev/null; quien; done
```

```text
p4-b7584c6f17f7 entrada -> gateway-2
p4-0c8596af0c2a entrada -> gateway
p4-0e95c0fb7b69 entrada -> gateway-2
p4-6fb9ab53e393 entrada -> gateway
```

Tumba un Gateway y sigue pidiendo. Todas siguen en HTTP 200:

```bash
docker stop --timeout 1 streaming-local-gateway-2-1
for i in 1 2 3; do peticion; done
docker start streaming-local-gateway-2-1
```

Para comparar uno y dos Gateways:

```bash
python3 infra/local/dev.py up --gateway-replicas 1 --service-discovery
for i in 1 2 3 4; do peticion > /dev/null; quien; done   # solo gateway
python3 infra/local/dev.py up --gateway-replicas 2 --service-discovery
```

### Cache-Aside

Necesita [k6](https://grafana.com/docs/k6/latest/set-up/install-k6/). Es una corrida corta de la serie A2:

```bash
python3 labs/p4-a2/catalog_bench.py series --dataset catalogo-semilla \
  --origin "$VAULT_ORIGIN" --ca "$VAULT_CA" --replicas 2 \
  --levels 5 --warmup 5 --duration 10 --repeats 1 --cold-repeats 1
```

Al final imprime la carpeta `test-results/p4-a2/...`. En `levels.csv` está el SQL por respuesta válida con y sin caché. Esta corrida no se repitió en la prueba local del 14 de diciembre.

### Replicación con reserva fría

Sin reserva, la página se cae y la API sigue:

```bash
docker stop --timeout 1 streaming-local-web-1
peticion /               # HTTP 503
peticion /api/taxonomy   # HTTP 200
docker start streaming-local-web-1
```

Con reserva, hay un ensayo aparte que crea su propio proyecto Docker, tumba el SSR, arranca la reserva y mide el tiempo:

```bash
python3 labs/p4-b3/exercise.py
```

Tarda varios minutos. Esta corrida no se repitió en la prueba local del 14 de diciembre.

### Service Discovery

```bash
docker exec streaming-local-discovery-registrar-1 sh /opt/discovery/watch.sh   # Ctrl+C para salir
```

En otra terminal:

```bash
docker stop --timeout 1 streaming-local-gateway-2-1   # en la primera, gateway-2 pasa a critical
peticion '/search?q=p4'; quien
docker start streaming-local-gateway-2-1              # vuelve a passing
```

### Cluster RabbitMQ

```bash
rabbit                                       # 3 nodos
docker stop streaming-local-broker-2-1
rabbit                                       # 2 nodos
docker start streaming-local-broker-2-1
sleep 15; rabbit                             # 3 nodos
```

Para la prueba completa, que cuenta los mensajes antes, durante y después de la caída del líder:

```bash
python3 infra/broker/cluster_recovery_test.py --output test-results/c5.json
jq '{result, failure, recovery}' test-results/c5.json
```

### Circuit Breaker

```bash
docker pause streaming-local-vod-1
for i in $(seq 1 16); do explorar & sleep 0.3; done | sort | uniq -c; wait
docker unpause streaming-local-vod-1
for s in gateway gateway-2; do
  docker logs --since 1m "streaming-local-$s-1" 2>&1 |
    jq -rc 'select(.event? == "circuit_state") | "\(.instance) \(.from) -> \(.to)"'
done
```

```text
16 {"parcial":true,"vod":"UNAVAILABLE","discovery":"AVAILABLE"}
gateway CLOSED -> OPEN
gateway-2 CLOSED -> OPEN
```

### Seguridad

```bash
peticion /api/taxonomy      # HTTP 200
peticion /actuator/health   # HTTP 404
```

## 4. Apagar

```bash
python3 infra/local/dev.py down
```

`down` conserva los datos. La próxima vez basta con `up`.

## 5. Problemas conocidos

- `all predefined address pools have been fully subnetted`: Docker se quedó sin redes. Borra las que no usa ningún contenedor con `docker network prune` y repite `up`.
- `RabbitMQ did not form the three-node cluster`: pasa si `broker-2` y `broker-3` formaron un clúster aparte. Si sus volúmenes son nuevos y no tienen datos, bórralos y repite `up`:

  ```bash
  docker rm -f streaming-local-broker-2-1 streaming-local-broker-3-1
  docker volume rm streaming-local_broker-data-2 streaming-local_broker-data-3
  python3 infra/local/dev.py up --gateway-replicas 2 --service-discovery
  ```

# Comandos cortos para probar Vault TV en local. Uso, desde la raíz del checkout:
#   source infra/local/vault-local.sh

VAULT_ENV="$PWD/infra/p1/.state-local/environment.env"
export VAULT_CA="$PWD/infra/p1/.state-local/ca.crt"
export VAULT_ORIGIN="$(sed -n 's/^WEB_ORIGIN=//p' "$VAULT_ENV")"

# Contenedores del proyecto con su estado.
vault_estado() {
  docker ps -a --filter label=com.docker.compose.project=streaming-local --format 'table {{.Names}}\t{{.Status}}'
}

# Una petición con ID propio:  peticion /api/screens/explore
peticion() {
  RID="p4-$(openssl rand -hex 6)"
  printf '%s %s ' "$(date +%T)" "$RID"
  curl -sS --cacert "$VAULT_CA" --max-time 8 -o /dev/null -H "X-Request-ID: $RID" \
    -w 'HTTP %{http_code}  %{time_total}s\n' "$VAULT_ORIGIN${1:-/api/screens/explore}"
}

# Una petición por segundo hasta Ctrl+C.
trafico() { while :; do peticion "${1:-/api/screens/explore}"; sleep 1; done; }

# Qué Gateway atendió una petición (sin argumento usa la última).
quien() {
  local rid=${1:-$RID} service
  for service in gateway gateway-2; do
    docker logs --since 5m "streaming-local-$service-1" 2>&1 |
      jq -rc --arg id "$rid" 'select(.event? == "gateway_request" and .requestId == $id)
        | "\(.requestId) \(if .origin == "edge" then "entrada" else "lectura interna del SSR" end) -> \(.instance)\(if .ssrTarget then " -> SSR " + .ssrTarget else "" end)"' 2>/dev/null
  done
}

# Estado de Explorar: parcial o completa.
explorar() {
  curl -sS --cacert "$VAULT_CA" --max-time 8 "$VAULT_ORIGIN/api/screens/explore" |
    jq -c '{parcial: .meta.partial, vod: .vods.status, discovery: .discovery.status}'
}

# Nodos vivos del clúster RabbitMQ.
rabbit() {
  docker exec -u rabbitmq streaming-local-broker-3-1 rabbitmq-diagnostics -q cluster_status --formatter json |
    jq -c '{nodos_vivos: .running_nodes}'
}

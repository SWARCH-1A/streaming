# Comandos cortos para operar Vault TV en AWS. Uso, desde la raíz del checkout:
#   source infra/cloud/vault.sh
# Requiere el kit del operador en infra/cloud/.state/ y el perfil AWS del equipo.

export AWS_PROFILE="${AWS_PROFILE:-vault-tv-terraform}" AWS_REGION="${AWS_REGION:-us-east-2}" AWS_PAGER=""
VAULT_INSTALLATION=vault-tv-p4-perf-20261214
VAULT_STATE="$PWD/infra/cloud/.state"
export VAULT_ORIGIN="https://$(python3 -c "import json;print(json.load(open('$VAULT_STATE/outputs.json'))['nodes']['edge']['public_ip'])"):3445"

# Lista las 8 máquinas con su estado.
vault_estado() {
  aws ec2 describe-instances --filters "Name=tag:Installation,Values=$VAULT_INSTALLATION" \
    --query 'sort_by(Reservations[].Instances[].{Rol:Tags[?Key==`Role`]|[0].Value,Estado:State.Name,IP:PublicIpAddress}, &Rol)' \
    --output table
}

# Entra a una máquina o corre un comando en ella:  vssh app-b 'docker ps'
vssh() {
  local role=$1 id ip
  shift
  read -r id ip <<< "$(aws ec2 describe-instances \
    --filters "Name=tag:Installation,Values=$VAULT_INSTALLATION" "Name=tag:Role,Values=$role" \
              'Name=instance-state-name,Values=running' \
    --query 'Reservations[].Instances[].[InstanceId,PublicIpAddress]' --output text)"
  if [[ -z "$ip" ]]; then echo "La máquina $role no está encendida" >&2; return 1; fi
  ssh -i "$VAULT_STATE/operator" -o IdentitiesOnly=yes -o ConnectTimeout=10 -o LogLevel=ERROR \
    -o "UserKnownHostsFile=$VAULT_STATE/known_hosts" -o "HostKeyAlias=vault-$id" "ubuntu@$ip" "$@"
}

# Una petición con ID propio:  peticion /api/screens/explore
peticion() {
  RID="p4-$(openssl rand -hex 6)"
  printf '%s %s ' "$(date +%T)" "$RID"
  curl -sS --max-time 8 -o /dev/null -H "X-Request-ID: $RID" \
    -w 'HTTP %{http_code}  %{time_total}s\n' "$VAULT_ORIGIN${1:-/api/screens/explore}"
}

# Una petición por segundo hasta Ctrl+C:  trafico /api/screens/explore
trafico() { while :; do peticion "${1:-/api/screens/explore}"; sleep 1; done; }

# Qué Gateway atendió una petición:  quien p4-abc123  (sin argumento usa la última)
quien() {
  local rid=${1:-$RID} pair role service
  for pair in 'app-a gateway' 'app-b gateway-2'; do
    read -r role service <<< "$pair"
    vssh "$role" "docker logs --since 5m streaming-local-$service-1 2>&1" |
      jq -rc --arg id "$rid" 'select(.event? == "gateway_request" and .requestId == $id)
        | "\(.requestId) \(if .origin == "edge" then "entrada" else "lectura interna del SSR" end) -> \(.instance)\(if .ssrTarget then " -> SSR " + .ssrTarget else "" end)"' 2>/dev/null
  done
}

# Estado de Explorar: parcial o completa, y si VOD y Discovery respondieron.
explorar() {
  curl -sS --max-time 8 "$VAULT_ORIGIN/api/screens/explore" |
    jq -c '{parcial: .meta.partial, vod: .vods.status, discovery: .discovery.status}'
}

# Nodos vivos del clúster RabbitMQ.
rabbit() {
  vssh chat 'docker exec -u rabbitmq streaming-local-broker-3-1 rabbitmq-diagnostics -q cluster_status --formatter json' |
    jq -c '{nodos_vivos: .running_nodes}'
}

#!/bin/sh
# Reconciles the inscribed Gateway instances with the registry (ADR-036).
# Desired state: one file per eligible instance under /run/discovery/targets, replaced by the
# operator. The loop is idempotent, re-inscribes after a registry restart and only uses the
# registrar token, which can write the Gateway group and nothing else.
set -u
API=${CONSUL_HTTP_ADDR:-https://consul:8501}
CA=/run/secrets/ca.crt
SERVICE=${DISCOVERY_SERVICE:-gateway-api}
PORT=${DISCOVERY_PORT:-8097}
INTERVAL=${DISCOVERY_RECONCILE_SECONDS:-2}
HEADER=$(mktemp)
trap 'rm -f "$HEADER"' EXIT
printf 'X-Consul-Token: %s\n' "$(cat /run/secrets/consul-registrar.token)" >"$HEADER"

log() {
  printf '{"event":"discovery_registrar","action":"%s","instance":"%s","status":"%s"}\n' "$1" "$2" "$3"
}

# Report a registry answer only when it changes, so an outage does not flood the log.
note() {
  key=$(printf '%s' "$1" | tr -c 'a-z0-9\n' '_')
  eval "previous=\${seen_$key:-}"
  if [ "$previous" != "$2" ]; then
    eval "seen_$key=\$2"
    log probe "$1" "$2"
  fi
}

call() { # method path [curl options...]
  method=$1
  path=$2
  shift 2
  curl -sS --fail -o /dev/null --max-time 3 --cacert "$CA" -H @"$HEADER" -X "$method" "$@" "$API$path"
}

definition() {
  jq -n --arg id "$SERVICE-$1" --arg service "$SERVICE" --arg host "$1" --argjson port "$PORT" '{
    ID: $id, Name: $service, Address: $host, Port: $port, Meta: {instance: $host},
    Check: {
      CheckID: ("health:" + $id), Name: "Gateway HTTPS /healthz",
      HTTP: ("https://" + $host + ":" + ($port | tostring) + "/healthz"), Method: "GET",
      TLSServerName: $host, TLSSkipVerify: false, Interval: "3s", Timeout: "2s"
    }
  }'
}

while :; do
  for instance in $DISCOVERY_ELIGIBLE; do
    case "$instance" in
      '' | *[!a-z0-9-]*) log invalid "$instance" skipped; continue ;;
    esac
    current=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --cacert "$CA" -H @"$HEADER" \
      "$API/v1/agent/service/$SERVICE-$instance")
    note "$instance" "$current"
    if [ -e "/run/discovery/targets/$instance" ]; then
      if [ "$current" = 404 ]; then
        if definition "$instance" | call PUT /v1/agent/service/register --data-binary @-; then
          log register "$instance" ok
        else
          log register "$instance" failed
        fi
      fi
    elif [ "$current" = 200 ]; then
      if call PUT "/v1/agent/service/deregister/$SERVICE-$instance"; then
        log deregister "$instance" ok
      else
        log deregister "$instance" failed
      fi
    fi
  done
  sleep "$INTERVAL"
done

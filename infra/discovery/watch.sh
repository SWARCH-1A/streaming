#!/bin/sh
# Operator view: one JSON line per change of the Gateway group health (Consul blocking queries).
# Runs inside the registrar container with its read scope; prints no token or payload.
set -u
API=${CONSUL_HTTP_ADDR:-https://consul:8501}
CA=/run/secrets/ca.crt
SERVICE=${DISCOVERY_SERVICE:-gateway-api}
HEADER=$(mktemp)
RESPONSE=$(mktemp)
trap 'rm -f "$HEADER" "$RESPONSE"' EXIT
printf 'X-Consul-Token: %s\n' "$(cat /run/secrets/consul-registrar.token)" >"$HEADER"
index=0
while :; do
  if ! body=$(curl -sS --fail --max-time 25 -D "$RESPONSE" --cacert "$CA" -H @"$HEADER" \
    "$API/v1/health/service/$SERVICE?index=$index&wait=20s" 2>/dev/null); then
    echo '{"event":"discovery_watch","status":"unavailable"}'
    index=0
    sleep 0.5
    continue
  fi
  next=$(tr -d '\r' <"$RESPONSE" | sed -n 's/^[Xx]-[Cc]onsul-[Ii]ndex: *\([0-9]*\)$/\1/p')
  printf '%s' "$body" | jq -c --arg index "${next:-0}" '{
    event: "discovery_watch", status: "ok", index: ($index | tonumber),
    instances: [.[] | {instance: .Service.Address,
      status: (if all(.Checks[]; .Status == "passing") then "passing"
               else ([.Checks[] | select(.Status != "passing") | .Status] | first) end)}]
  }'
  if [ -z "$next" ] || [ "$next" -lt "$index" ]; then index=0; else index=$next; fi
done

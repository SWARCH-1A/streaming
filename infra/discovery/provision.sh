#!/bin/sh
# Idempotent ACL provisioning of the B4 registry (ADR-036).
# Secrets travel only through mounted files and stdin; nothing secret reaches argv or the log.
set -eu
API=${CONSUL_HTTP_ADDR:-https://consul:8501}
CA=/run/secrets/ca.crt
PROVISION=/run/secrets/consul-provision.json
POLICIES=/opt/discovery/policies
HEADER=$(mktemp)
trap 'rm -f "$HEADER"' EXIT
printf 'X-Consul-Token: %s\n' "$(cat /run/secrets/consul-management.token)" >"$HEADER"

api() { # method path [curl options...]
  method=$1
  path=$2
  shift 2
  curl -sS --fail --max-time 5 --cacert "$CA" -H @"$HEADER" -X "$method" "$@" "$API$path"
}

attempt=0
until api GET /v1/acl/policies -o /dev/null 2>/dev/null; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 90 ]; then
    echo '{"event":"discovery_provision","status":"registry_unavailable"}'
    exit 1
  fi
  sleep 1
done

policy() { # name rules-file
  body=$(jq -n --arg name "$1" --rawfile rules "$POLICIES/$2" '{Name: $name, Rules: $rules}')
  existing=$(api GET "/v1/acl/policy/name/$1" 2>/dev/null | jq -r '.ID // empty' || true)
  if [ -n "$existing" ]; then
    printf '%s' "$body" | api PUT "/v1/acl/policy/$existing" --data-binary @- -o /dev/null
  else
    printf '%s' "$body" | api PUT /v1/acl/policy --data-binary @- -o /dev/null
  fi
}

token() { # role policy description
  accessor=$(jq -r --arg role "$1" '.[$role].accessor' "$PROVISION")
  case "$accessor" in *[!0-9a-f-]* | '') echo '{"event":"discovery_provision","status":"invalid_accessor"}'; exit 1 ;; esac
  if api GET "/v1/acl/token/$accessor" -o /dev/null 2>/dev/null; then
    jq --arg policy "$2" --arg text "$3" '{Description: $text, Policies: [{Name: $policy}]}' "$PROVISION" |
      api PUT "/v1/acl/token/$accessor" --data-binary @- -o /dev/null
  else
    jq --arg role "$1" --arg policy "$2" --arg text "$3" \
      '{AccessorID: .[$role].accessor, SecretID: .[$role].secret, Description: $text, Policies: [{Name: $policy}]}' \
      "$PROVISION" | api PUT /v1/acl/token --data-binary @- -o /dev/null
  fi
}

policy vaulttv-agent agent.hcl
policy vaulttv-gateway-registrar registrar.hcl
policy vaulttv-ssr-discovery ssr.hcl
token agent vaulttv-agent "Consul server agent"
token registrar vaulttv-gateway-registrar "Inscription of the Gateway group"
token ssr vaulttv-ssr-discovery "Web SSR read of the Gateway group"
echo '{"event":"discovery_provision","status":"ready","policies":3,"tokens":3}'

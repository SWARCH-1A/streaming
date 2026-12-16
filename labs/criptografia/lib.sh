# Funciones compartidas por las demostraciones de seguridad de Vault TV.
# No se ejecuta directamente: cada script la carga con ". lib.sh".
#
# Cada petición se envía de verdad al WAF del entorno local (curl, openssl o docker)
# y la terminal muestra lo enviado (→) y lo recibido (←).

DIR=${DIR:-$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)}
ROOT=$(CDPATH= cd -- "$DIR/../.." && pwd)
ESTADO_P1="$ROOT/infra/p1/.state-local"
ESTADO="$DIR/.estado"          # cuentas ficticias reutilizables; ignorado por git
PROYECTO=${VAULT_PROYECTO:-streaming-local}
PASADAS=0
FALLIDAS=0
PAUSA=0

for argumento in "$@"; do
    case $argumento in
        --pausa) PAUSA=1 ;;
        --sin-color) NO_COLOR=1 ;;
        -h|--help) sed -n '2,$ { /^#/!q; s/^# \{0,1\}//p; }' "$0"; exit 0 ;;
    esac
done

if { [ -t 1 ] || [ -n "${FORCE_COLOR:-}" ]; } && [ -z "${NO_COLOR:-}" ]; then
    NEG=$(printf '\033[1m'); TENUE=$(printf '\033[2m'); RESET=$(printf '\033[0m')
    VERDE=$(printf '\033[32m'); ROJO=$(printf '\033[31m'); AMARILLO=$(printf '\033[33m')
    CIAN=$(printf '\033[36m'); AZUL=$(printf '\033[34m')
else
    NEG=; TENUE=; RESET=; VERDE=; ROJO=; AMARILLO=; CIAN=; AZUL=
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/vault-lab.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
trap 'exit 130' INT TERM

# ---------------------------------------------------------------- presentación

titulo() {   # titulo "RNF-SEG-01" "Texto" 
    printf '\n%s%s%s\n' "$NEG$CIAN" "════════════════════════════════════════════════════════════════════════" "$RESET"
    printf '%s%s  ·  %s%s\n' "$NEG$CIAN" "$1" "$2" "$RESET"
    printf '%s%s%s\n' "$NEG$CIAN" "════════════════════════════════════════════════════════════════════════" "$RESET"
}

requisito() {   # requisito "RNF-SEG-01.1" "El sistema debe ..."
    printf '  %s%s%s %s\n' "$NEG" "$1" "$RESET" "$2"
}

paso() {   # paso "Qué vamos a hacer"
    printf '\n%s▶ %s%s\n' "$NEG$AZUL" "$1" "$RESET"
    if [ "$PAUSA" = 1 ] && [ -r /dev/tty ]; then
        printf '%s  (Enter para continuar)%s' "$TENUE" "$RESET"
        read -r _ </dev/tty
        printf '\r\033[K'
    fi
}

nota() { printf '  %s%s%s\n' "$TENUE" "$1" "$RESET"; }

ok() {
    PASADAS=$((PASADAS + 1))
    printf '  %s[ OK ]%s %s\n' "$NEG$VERDE" "$RESET" "$1"
}

mal() {
    FALLIDAS=$((FALLIDAS + 1))
    printf '  %s[FALLO]%s %s\n' "$NEG$ROJO" "$RESET" "$1"
}

afirmar() {   # afirmar "descripción" comando...   (OK si el comando termina con 0)
    _desc=$1; shift
    if "$@"; then ok "$_desc"; else mal "$_desc"; fi
}

igual() {   # igual "descripción" esperado obtenido
    if [ "$2" = "$3" ]; then ok "$1"; else mal "$1 (esperado: $2 · obtenido: $3)"; fi
}

finalizar() {
    printf '\n%s────────────────────────────────────────────────────────────────────────%s\n' "$TENUE" "$RESET"
    if [ "$FALLIDAS" -eq 0 ]; then
        printf '%sRESULTADO: %s comprobaciones correctas, 0 fallidas.%s\n' "$NEG$VERDE" "$PASADAS" "$RESET"
        exit 0
    fi
    printf '%sRESULTADO: %s correctas, %s FALLIDAS.%s\n' "$NEG$ROJO" "$PASADAS" "$FALLIDAS" "$RESET"
    exit 1
}

# ---------------------------------------------------------------------- entorno

faltan=
for herramienta in curl jq openssl docker; do
    command -v "$herramienta" >/dev/null 2>&1 || faltan="$faltan $herramienta"
done
if [ -n "$faltan" ]; then
    printf 'Faltan herramientas:%s\n' "$faltan" >&2
    exit 3
fi

ctr() { printf '%s-%s-1' "$PROYECTO" "$1"; }   # nombre del contenedor de un servicio

D() { docker "$@" 2>/dev/null; }                # docker sin el ruido de configuración

preparar_entorno() {
    if [ ! -f "$ESTADO_P1/environment.env" ] || [ ! -f "$ESTADO_P1/ca.crt" ]; then
        printf '%sNo hay un entorno local inicializado.%s\nLevántalo desde la raíz del repositorio:\n  python3 infra/local/dev.py up\n' "$ROJO" "$RESET" >&2
        exit 3
    fi
    CA=${VAULT_CA:-$ESTADO_P1/ca.crt}
    ORIGIN=${VAULT_ORIGIN:-$(sed -n 's/^WEB_ORIGIN=//p' "$ESTADO_P1/environment.env")}
    MOBILE_ORIGIN=${VAULT_MOBILE_ORIGIN:-$(sed -n 's/^MOBILE_ORIGIN=//p' "$ESTADO_P1/environment.env")}
    SERVIDOR=${ORIGIN#https://}                  # host:puerto de la entrada web
    SERVIDOR_MOVIL=${MOBILE_ORIGIN#https://}     # host:puerto de la entrada móvil
    codigo=$(curl -sS --cacert "$CA" --max-time 8 -o /dev/null -w '%{http_code}' \
        -H 'Accept: application/json' "$ORIGIN/api/taxonomy" 2>/dev/null) || codigo=000
    if [ "$codigo" != 200 ]; then
        printf '%sVault TV no responde en %s (HTTP %s).%s\nLevántalo desde la raíz del repositorio:\n  python3 infra/local/dev.py up\n' "$ROJO" "$ORIGIN" "$codigo" "$RESET" >&2
        exit 3
    fi
    mkdir -p "$ESTADO"
    printf '%sEntorno local desechable · cuentas ficticias · %s%s\n' "$TENUE" "$ORIGIN" "$RESET"
    printf '%s→ petición enviada   ← respuesta recibida   [oculto] credencial protegida%s\n' "$TENUE" "$RESET"
}

# ------------------------------------------------------------------ HTTP visible

# JSON con los valores secretos recortados y marcados.
OCULTAR='def m: if type=="string" then (.[0:4] + "…[oculto]") else . end;
         walk(if type=="object" then with_entries(
              if (.key | test("^(password|newPassword)$")) then .value = "[oculto]"
              elif (.key | test("^(accessToken|recoveryToken|token)$")) then .value |= m
              else . end) else . end)'

json_visible() {   # json_visible archivo [filtro] → imprime sangrado y enmascarado
    jq -e "${2:-.} | $OCULTAR" "$1" 2>/dev/null | sed 's/^/        /'
}

# llamar MÉTODO RUTA [-s] [-m] [-t TOKEN] [-d JSON] [-H "Cab: valor"] [-g PATRÓN] [-j FILTRO_JQ]   (las opciones van en cualquier orden)
#   -s silencioso (preparación)   -m entrada móvil   -g mostrar solo las líneas con PATRÓN   -j resumir el cuerpo con jq
# Deja en STATUS el código HTTP y en $BODY / $HDR los archivos de la respuesta.
BODY="$TMP/cuerpo"
HDR="$TMP/cabeceras"
llamar() {
    _s=0; _tok=; _data=; _base=$ORIGIN; _g=; _j=; _metodo=; _ruta=; : > "$TMP/pet.hdr"
    while [ $# -gt 0 ]; do
        case $1 in
            -s) _s=1; shift ;;
            -m) _base=$MOBILE_ORIGIN; shift ;;
            -t) _tok=$2; shift 2 ;;
            -d) _data=$2; shift 2 ;;
            -g) _g=$2; shift 2 ;;
            -j) _j=$2; shift 2 ;;
            -H) printf '%s\n' "$2" >> "$TMP/pet.hdr"; shift 2 ;;
            *) if [ -z "${_metodo:-}" ]; then _metodo=$1; else _ruta=$1; fi; shift ;;
        esac
    done
    case $_ruta in http*) _url=$_ruta ;; *) _url=$_base$_ruta ;; esac
    grep -qi '^Accept:' "$TMP/pet.hdr" || printf 'Accept: application/json\n' >> "$TMP/pet.hdr"
    [ -n "$_tok" ] && printf 'Authorization: Bearer %s\n' "$_tok" >> "$TMP/pet.hdr"
    if [ -n "$_data" ]; then
        printf 'Content-Type: application/json\n' >> "$TMP/pet.hdr"
        printf '%s' "$_data" > "$TMP/pet.json"
    fi
    if [ "$_metodo" != GET ]; then
        printf 'Idempotency-Key: %s\n' "$(uuidgen 2>/dev/null || openssl rand -hex 16)" >> "$TMP/pet.hdr"
    fi

    if [ "$_s" = 0 ]; then
        printf '\n  %s→ %s %s%s\n' "$NEG$AMARILLO" "$_metodo" "$_url" "$RESET"
        sed -e 's/^\(Authorization: Bearer [^ ]\{4\}\).*/\1…[oculto]/' -e 's/^/      /' "$TMP/pet.hdr"
        if [ -n "$_data" ]; then
            printf '%s' "$_data" > "$TMP/pet.vis"
            json_visible "$TMP/pet.vis" || printf '        %s\n' "$_data"
        fi
    fi

    set -- -sS --cacert "$CA" --max-time 20 -D "$HDR" -o "$BODY" -w '%{http_code} %{time_total}' \
        -X "$_metodo" -H "@$TMP/pet.hdr"
    [ -n "$_data" ] && set -- "$@" --data-binary "@$TMP/pet.json"
    : > "$BODY"; : > "$HDR"
    if _salida=$(curl "$@" "$_url" 2>"$TMP/curl.err"); then
        STATUS=${_salida%% *}
        _ms=$(awk -v t="${_salida#* }" 'BEGIN { printf "%d", t * 1000 }')
    else
        STATUS=000; _ms=0
    fi

    [ "$_s" = 1 ] && return 0
    if [ "$STATUS" = 000 ]; then
        printf '  %s← sin respuesta HTTP%s · %s\n' "$NEG$ROJO" "$RESET" "$(head -1 "$TMP/curl.err")"
        return 0
    fi
    _linea=$(head -1 "$HDR" | tr -d '\r')
    if [ "$STATUS" -ge 400 ]; then _c=$ROJO; else _c=$VERDE; fi
    printf '  %s← %s%s  %s(%s ms)%s\n' "$NEG$_c" "$_linea" "$RESET" "$TENUE" "$_ms" "$RESET"
    tr -d '\r' < "$HDR" | grep -i -E '^(content-type|retry-after|location|www-authenticate|set-cookie):' \
        | sed -e 's/^\([Ss]et-[Cc]ookie: [^=]*\)=.*/\1=…[oculto]/' -e 's/^/      /' | head -6
    if jq -e . "$BODY" >/dev/null 2>&1; then
        [ -n "$_j" ] && printf '      %s(vista resumida del cuerpo; el original está completo)%s\n' "$TENUE" "$RESET"
        json_visible "$BODY" "${_j:-.}" | head -${LINEAS_MAX:-30}
    elif [ -n "$_g" ]; then
        grep -o -E ".{0,60}$_g.{0,60}" "$BODY" | head -3 | sed 's/^/        …/; s/$/…/'
    elif [ -s "$BODY" ]; then
        head -c 300 "$BODY" | sed 's/^/        /'; printf '\n'
    else
        printf '      %s(sin cuerpo)%s\n' "$TENUE" "$RESET"
    fi
    return 0
}

campo() { jq -r "$1 // empty" "$BODY" 2>/dev/null; }   # campo '.requestId'

esperar() {   # esperar CÓDIGO "descripción": compara el último STATUS
    if [ "$STATUS" = "$1" ]; then ok "HTTP $STATUS · $2"; else mal "esperaba HTTP $1 y llegó $STATUS · $2"; fi
}

# ---------------------------------------------------------------------- cuentas

# cuenta ROL [nueva]  → U_HANDLE U_PASS U_TOKEN U_CANAL
# Reutiliza la cuenta ficticia de ese rol si existe (el registro admite 10 altas por hora y por IP).
cuenta() {
    _rol=$1; _nueva=${2:-}
    if [ -z "$_nueva" ] && [ -f "$ESTADO/cuentas" ]; then
        _fila=$(grep "^$_rol " "$ESTADO/cuentas" | tail -1)
        if [ -n "$_fila" ]; then
            # shellcheck disable=SC2086
            set -- $_fila; U_HANDLE=$2; U_PASS=$3; U_CANAL=$4
            if iniciar_sesion; then return 0; fi
        fi
    fi
    U_HANDLE=${_rol}_$(openssl rand -hex 3)
    U_PASS="Vault-$(openssl rand -hex 9)"
    llamar -s POST /api/identity/registrations -d "$(jq -nc --arg h "$U_HANDLE" --arg p "$U_PASS" \
        '{handle:$h, email:($h+"@example.test"), password:$p}')"
    if [ "$STATUS" != 201 ]; then
        printf '%sNo se pudo crear la cuenta ficticia (HTTP %s).%s\n' "$ROJO" "$STATUS" "$RESET" >&2
        [ "$STATUS" = 429 ] && printf 'El registro admite 10 altas nuevas por hora y por IP (RNF-031). Espera a que se libere la ventana.\n' >&2
        exit 3
    fi
    U_CANAL=$(campo .channelId)
    [ "$_rol" = admin ] && sql_silencioso "UPDATE identity.accounts SET account_role='ADMIN' WHERE handle='$U_HANDLE';"
    printf '%s %s %s %s\n' "$_rol" "$U_HANDLE" "$U_PASS" "$U_CANAL" >> "$ESTADO/cuentas"
    iniciar_sesion || { printf 'No se pudo iniciar sesión con la cuenta nueva\n' >&2; exit 3; }
}

iniciar_sesion() {
    llamar -s POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" --arg p "$U_PASS" '{login:$h, password:$p}')"
    [ "$STATUS" = 200 ] || return 1
    U_TOKEN=$(campo .accessToken)
}

# ------------------------------------------------------------------ PostgreSQL

sql_silencioso() { printf '%s\n' "$1" | D exec -i "$(ctr core-db)" psql -XAt -U core -d core -v ON_ERROR_STOP=1 >/dev/null; }

sql() {   # sql "SELECT ..." → imprime la consulta y el resultado; deja el resultado en SQL_SALIDA
    printf '\n  %s⛁ psql (contenedor %s)%s\n' "$NEG$AMARILLO" "$(ctr core-db)" "$RESET"
    printf '%s\n' "$1" | sed 's/^/      /'
    SQL_SALIDA=$(printf '%s\n' "$1" | D exec -i "$(ctr core-db)" psql -XA -F '  |  ' -U core -d core -v ON_ERROR_STOP=1) || SQL_SALIDA=
    printf '%s\n' "$SQL_SALIDA" | sed 's/^/      /'
}

# ------------------------------------------------------------------------ varios

sha256() { printf '%s' "$1" | openssl dgst -sha256 -r | cut -d' ' -f1; }

esperar_hasta() {   # esperar_hasta SEGUNDOS comando...   → 0 si el comando tiene éxito antes del plazo
    _plazo=$(( $(date +%s) + $1 )); shift
    while [ "$(date +%s)" -lt "$_plazo" ]; do
        if "$@"; then return 0; fi
        sleep 1
    done
    return 1
}

#!/bin/sh
# RNF-SEG-04 · Segmentación de red y control de acceso
#
# Parte 1 (red): muestra las redes Docker del despliegue e intenta llegar a PostgreSQL desde el
#   equipo anfitrión, desde el WAF, desde un proxy y desde un Gateway. Solo Core debe lograrlo.
# Parte 2 (acceso): intenta modificar el canal de otra cuenta y abrir el panel de
#   administración sin permiso, y comprueba que el estado no cambió.
#
# Uso:  sh labs/criptografia/04-segmentacion-acceso.sh [--pausa] [--sin-color]
#   --pausa  espera Enter entre pasos (para exponer en vivo)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$DIR/lib.sh"
preparar_entorno

titulo "RNF-SEG-04" "Segmentación de red y pérdida de control de acceso"
requisito "RNF-SEG-04.1" "PostgreSQL de Core solo debe ser alcanzable desde Core: red interna exclusiva y sin puerto publicado."
requisito "RNF-SEG-04.2" "Los componentes de la entrada pública (WAF, proxies) y los Gateways no deben alcanzar la base de datos."
requisito "RNF-SEG-04.3" "Las redes de datos no deben tener salida a Internet."
requisito "RNF-SEG-04.4" "Una operación protegida debe exigir sesión válida: sin sesión o con token inválido se rechaza."
requisito "RNF-SEG-04.5" "Una cuenta no debe poder modificar el canal de otra; el rechazo no cambia el estado."
requisito "RNF-SEG-04.6" "Las funciones de administración solo deben responder a cuentas administradoras."

# ================================================================== PARTE 1 · RED
nombre_red() { printf '%s_%s' "$PROYECTO" "$1"; }
miembros() {   # miembros RED → nombres de servicio de los contenedores conectados
    D network inspect "$(nombre_red "$1")" --format '{{range $id, $c := .Containers}}{{$c.Name}} {{end}}' |
        tr ' ' '\n' | grep . | sed -e "s/^$PROYECTO-//" -e 's/-1$//' | sort | paste -sd' ' -
}

paso "Mapa de redes: quién comparte red con quién"
printf '      %-16s %-9s %s\n' "RED" "INTERNA" "SERVICIOS CONECTADOS"
for red in edge gateway-ingress core-data; do
    interna=$(D network inspect "$(nombre_red "$red")" --format '{{.Internal}}')
    printf '      %-16s %-9s %s\n' "$red" "$interna" "$(miembros "$red")"
done
nota "edge es la red pública (WAF y proxies). core-data es interna y solo la comparten Core y su base."
igual "core-data es una red interna (sin salida a Internet)" true "$(D network inspect "$(nombre_red core-data)" --format '{{.Internal}}')"
igual "solo Core y su PostgreSQL comparten core-data (RNF-SEG-04.1)" "core core-db" "$(miembros core-data)"
igual "la frontera pública solo contiene WAF y proxies" "proxy proxy-mobile waf" "$(miembros edge)"

paso "PostgreSQL no publica ningún puerto en el equipo anfitrión"
printf '\n  %s→ docker port %s%s\n' "$NEG$AMARILLO" "$(ctr core-db)" "$RESET"
PUERTOS=$(D port "$(ctr core-db)")
printf '      %s\n' "${PUERTOS:-(sin puertos publicados)}"
afirmar "la lista de puertos publicados está vacía (RNF-SEG-04.1)" test -z "$PUERTOS"
printf '\n  %s→ nc -z 127.0.0.1 5432   (desde este equipo)%s\n' "$NEG$AMARILLO" "$RESET"
if nc -z -w 2 127.0.0.1 5432 2>"$TMP/nc.err"; then
    mal "el puerto 5432 acepta conexiones desde el anfitrión"
else
    printf '  %s← conexión rechazada%s\n' "$NEG$ROJO" "$RESET"
    ok "nadie fuera de Docker llega a PostgreSQL por el puerto 5432"
fi

intento() {   # intento SERVICIO "etiqueta"  → ejecuta nc contra core-db:5432 desde ese contenedor
    printf '\n  %s→ docker exec %s nc -z -w 3 core-db 5432%s\n' "$NEG$AMARILLO" "$(ctr "$1")" "$RESET"
    SALIDA=$(D exec "$(ctr "$1")" sh -c 'nc -z -w 3 core-db 5432 2>&1; echo "código=$?"' | tr -d '\r')
    printf '%s\n' "$SALIDA" | sed 's/^/      /'
    case $SALIDA in *código=0*) return 1 ;; *) return 0 ;; esac
}

paso "Desde el WAF (la entrada pública) hacia PostgreSQL"
intento waf; afirmar "el WAF no alcanza la base de datos (RNF-SEG-04.2)" test $? -eq 0
paso "Desde el proxy hacia PostgreSQL"
intento proxy; afirmar "el proxy no alcanza la base de datos (RNF-SEG-04.2)" test $? -eq 0
paso "Desde un Gateway hacia PostgreSQL"
intento gateway; afirmar "el Gateway no alcanza la base de datos (RNF-SEG-04.2)" test $? -eq 0

paso "Control positivo: desde Core hacia PostgreSQL sí hay conexión"
printf '\n  %s→ docker exec %s bash -c "exec 3<>/dev/tcp/core-db/5432"%s\n' "$NEG$AMARILLO" "$(ctr core)" "$RESET"
if D exec "$(ctr core)" bash -c 'exec 3<>/dev/tcp/core-db/5432' 2>/dev/null; then
    printf '      conexión TCP establecida\n'; ok "Core sí alcanza su base de datos (la segmentación no rompe el servicio)"
else
    mal "Core no alcanza su base de datos"
fi

paso "La base de datos no puede salir a Internet"
printf '\n  %s→ docker exec %s nc -z -w 3 1.1.1.1 443%s\n' "$NEG$AMARILLO" "$(ctr core-db)" "$RESET"
if D exec "$(ctr core-db)" nc -z -w 3 1.1.1.1 443 >/dev/null 2>&1; then
    mal "PostgreSQL alcanzó Internet"
else
    printf '  %s← sin ruta hacia Internet%s\n' "$NEG$ROJO" "$RESET"
    ok "la red interna bloquea la salida (RNF-SEG-04.3)"
fi

# ======================================================== PARTE 2 · CONTROL DE ACCESO
cuenta dueno;    DUENO=$U_TOKEN; DUENO_CANAL=$U_CANAL; DUENO_HANDLE=$U_HANDLE
cuenta intruso;  INTRUSO=$U_TOKEN; INTRUSO_HANDLE=$U_HANDLE
cuenta admin;    ADMIN=$U_TOKEN
nota "Cuentas ficticias: dueño $DUENO_HANDLE, intruso $INTRUSO_HANDLE y un administrador."
CANAL=/api/channels/$DUENO_CANAL
CAMBIO='{"description":"Descripción puesta por quien NO es el dueño"}'

paso "Estado inicial del canal del dueño"
llamar GET "$CANAL" -j '.channel | {channelId, description, channelVersion}'
ANTES=$(jq -S -c '.channel' "$BODY")

paso "Sin credenciales: intentar modificar el canal"
llamar PATCH "$CANAL" -d "$CAMBIO"
esperar 403 "rechazado sin sesión ni token anti-CSRF (RNF-SEG-04.4)"

paso "Con un token inválido"
llamar PATCH "$CANAL" -d "$CAMBIO" -t "token-inventado-0000000000000000000000000"
esperar 401 "token inválido rechazado (RNF-SEG-04.4)"

paso "Con la sesión de OTRA cuenta (control de acceso roto si esto funcionara)"
llamar PATCH "$CANAL" -d "$CAMBIO" -t "$INTRUSO"
esperar 403 "la cuenta ajena no puede modificar el canal (RNF-SEG-04.5)"

paso "El canal sigue exactamente igual"
llamar GET "$CANAL" -j '.channel | {channelId, description, channelVersion}'
igual "el estado del canal no cambió tras los intentos denegados" "$ANTES" "$(jq -S -c '.channel' "$BODY")"

paso "Con la sesión del propietario, la misma petición sí funciona"
llamar PATCH "$CANAL" -d '{"description":"Clase de seguridad con control de acceso"}' -t "$DUENO"
esperar 200 "el propietario puede modificar su canal"
llamar -s GET "$CANAL"
igual "el cambio autorizado quedó guardado" "Clase de seguridad con control de acceso" "$(campo .channel.description)"

paso "Panel de administración sin sesión"
llamar GET "/api/admin/audit-events?producer=waf&limit=1"
esperar 401 "sin sesión no se abre el panel (RNF-SEG-04.6)"

paso "Panel de administración con una cuenta común"
llamar GET "/api/admin/audit-events?producer=waf&limit=1" -t "$INTRUSO"
esperar 403 "una cuenta común no es administradora (RNF-SEG-04.6)"

paso "Panel de administración con la cuenta administradora"
llamar GET "/api/admin/audit-events?producer=waf&limit=1" -t "$ADMIN" -j '{eventos: (.items | length)}'
esperar 200 "la administradora sí accede"

finalizar

#!/bin/sh
# RNF-SEG-03 · TLS y canal de transporte seguro
#
# Abre conexiones reales contra las dos entradas de Vault TV (web y móvil) y muestra la versión
# de TLS, el cifrado y el certificado. Después intenta conexiones que deben fallar: CA
# desconocida, nombre incorrecto, HTTP plano, TLS 1.1 y un cifrado débil. Termina con la
# conexión cifrada entre Core y PostgreSQL.
#
# Uso:  sh labs/criptografia/03-tls.sh [--pausa] [--sin-color]
#   --pausa  espera Enter entre pasos (para exponer en vivo)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$DIR/lib.sh"
preparar_entorno

titulo "RNF-SEG-03" "TLS y canal de transporte seguro"
requisito "RNF-SEG-03.1" "El sistema debe atender las entradas web y móvil solo por HTTPS, con TLS 1.2 o 1.3 y un certificado válido."
requisito "RNF-SEG-03.2" "El cliente debe rechazar un certificado de una CA desconocida o emitido para otro nombre."
requisito "RNF-SEG-03.3" "El puerto HTTPS no debe atender HTTP plano."
requisito "RNF-SEG-03.4" "El servidor debe rechazar protocolos obsoletos (TLS 1.1) y cifrados débiles."
requisito "RNF-SEG-03.5" "El servidor debe indicar HSTS para que el navegador no vuelva a HTTP."
requisito "RNF-SEG-03.6" "La conexión interna de Core con PostgreSQL también debe ir cifrada."

HOST_WEB=${SERVIDOR%:*}; PUERTO_WEB=${SERVIDOR##*:}
PUERTO_MOVIL=${SERVIDOR_MOVIL##*:}

# Ejecuta openssl s_client y deja la salida en $TMP/tls.txt.
handshake() {   # handshake DESTINO NOMBRE [opciones de openssl...]
    _dest=$1; _nombre=$2; shift 2
    printf '\n  %s→ openssl s_client -connect %s -servername %s %s%s\n' "$NEG$AMARILLO" "$_dest" "$_nombre" "$(printf '%s' "$*" | sed "s#$ROOT/##g; s#$TMP/##g")" "$RESET"
    openssl s_client -connect "$_dest" -servername "$_nombre" "$@" </dev/null >"$TMP/tls.txt" 2>&1
}
mostrar_tls() {
    grep -E 'subject=|issuer=|Protocol *:|New, |Verification|Verify return code' "$TMP/tls.txt" | sed 's/^/      /' | head -8
}

# --------------------------------------------------------------- entradas válidas
for entrada in web movil; do
    if [ "$entrada" = web ]; then DEST=$SERVIDOR; NOMBRE=$HOST_WEB; else DEST=$SERVIDOR_MOVIL; NOMBRE=$HOST_WEB; fi
    ETIQUETA=$entrada; [ "$entrada" = movil ] && ETIQUETA=móvil
    paso "Negociar TLS con la entrada $ETIQUETA ($DEST) validando la CA del proyecto"
    handshake "$DEST" "$NOMBRE" -CAfile "$CA" -verify_return_error
    mostrar_tls
    afirmar "TLS 1.2 o 1.3 negociado (RNF-SEG-03.1)" grep -q -E 'TLSv1\.[23]' "$TMP/tls.txt"
    afirmar "el certificado fue verificado contra la CA del proyecto" grep -q 'Verify return code: 0 (ok)' "$TMP/tls.txt"
    paso "Enviar una petición HTTPS por la entrada $ETIQUETA"
    if [ "$entrada" = web ]; then
        llamar GET /api/taxonomy -j '{categorias: (.categories | length)}'
    else
        llamar -m GET /api/taxonomy -j '{categorias: (.categories | length)}'
    fi
    esperar 200 "respuesta por el canal cifrado"
done

paso "Los nombres que cubre el certificado de la entrada web"
openssl s_client -connect "$SERVIDOR" -servername "$HOST_WEB" -CAfile "$CA" </dev/null 2>/dev/null |
    openssl x509 -noout -text | grep -A1 'Subject Alternative Name' | sed 's/^ */      /'
openssl s_client -connect "$SERVIDOR" -servername "$HOST_WEB" -CAfile "$CA" </dev/null 2>/dev/null |
    openssl x509 -noout -dates | sed 's/^/      /'

# -------------------------------------------------------------------------- HSTS
paso "HSTS: la respuesta ordena al navegador usar siempre HTTPS"
llamar GET /api/taxonomy -j '{categorias: (.categories | length)}'
tr -d '\r' < "$HDR" | grep -i '^strict-transport-security' | sed 's/^/      /'
afirmar "la respuesta incluye Strict-Transport-Security (RNF-SEG-03.5)" grep -qi '^strict-transport-security' "$HDR"

# ------------------------------------------------------------ certificados no válidos
paso "CA desconocida: el cliente solo confía en una CA falsa creada ahora mismo"
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$TMP/falsa.key" -out "$TMP/falsa.crt" \
    -subj "/CN=CA-falsa-del-laboratorio" -days 1 >/dev/null 2>&1
SOLO_CA_FALSA="-CAfile $TMP/falsa.crt"
if openssl s_client -help 2>&1 | grep -q 'no-CAstore'; then   # OpenSSL 3: ignora también el almacén del sistema
    SOLO_CA_FALSA="-no-CAfile -no-CApath -no-CAstore $SOLO_CA_FALSA"
fi
# shellcheck disable=SC2086
handshake "$SERVIDOR" "$HOST_WEB" $SOLO_CA_FALSA -verify_return_error
grep -E 'verify error|Verify return code|alert' "$TMP/tls.txt" | sed 's/^/      /' | head -4
afirmar "conexión rechazada: el certificado del servidor no se puede verificar (RNF-SEG-03.2)" \
    grep -q -E 'unable to get local issuer|self.signed|verify error' "$TMP/tls.txt"

paso "Nombre incorrecto: el certificado es válido, pero se pide otro nombre de servidor"
printf '\n  %s→ GET https://otro.example.test:%s/api/taxonomy  (resuelto a 127.0.0.1)%s\n' "$NEG$AMARILLO" "$PUERTO_WEB" "$RESET"
if curl -sS --cacert "$CA" --max-time 8 --resolve "otro.example.test:$PUERTO_WEB:127.0.0.1" \
        "https://otro.example.test:$PUERTO_WEB/api/taxonomy" >/dev/null 2>"$TMP/curl.err"; then
    mal "se aceptó un certificado emitido para otro nombre"
else
    printf '  %s← sin respuesta HTTP:%s %s\n' "$NEG$ROJO" "$RESET" "$(head -1 "$TMP/curl.err")"
    afirmar "el cliente cortó la conexión antes de enviar la petición (RNF-SEG-03.2)" grep -q 'subject name' "$TMP/curl.err"
fi

# ------------------------------------------------------------------- HTTP plano
paso "HTTP plano contra el puerto HTTPS"
llamar GET "http://$HOST_WEB:$PUERTO_WEB/api/taxonomy"
esperar 400 "el puerto HTTPS no atiende HTTP plano y no entrega datos (RNF-SEG-03.3)"
afirmar "la respuesta no contiene el catálogo" sh -c "! grep -q categories '$BODY'"

# ------------------------------------------------------- protocolos y cifrados débiles
paso "Protocolo obsoleto: el cliente solo ofrece TLS 1.0 y 1.1"
printf '\n  %s→ curl --tlsv1.0 --tls-max 1.1 https://%s/api/taxonomy%s\n' "$NEG$AMARILLO" "$SERVIDOR" "$RESET"
if curl -sS --cacert "$CA" --max-time 8 --tlsv1.0 --tls-max 1.1 "$ORIGIN/api/taxonomy" >/dev/null 2>"$TMP/curl.err"; then
    mal "el servidor aceptó TLS 1.1"
else
    printf '  %s← sin respuesta HTTP:%s %s\n' "$NEG$ROJO" "$RESET" "$(head -1 "$TMP/curl.err")"
    if grep -qi 'protocol version' "$TMP/curl.err"; then
        ok "el servidor respondió con una alerta de versión de protocolo (RNF-SEG-03.4)"
    else
        nota "Este curl local ya no ofrece TLS 1.1, así que el servidor no llegó a responder. Prueba omitida."
    fi
fi

paso "Cifrado débil: el cliente solo ofrece AES256-SHA (CBC, sin secreto perfecto hacia adelante)"
handshake "$SERVIDOR" "$HOST_WEB" -CAfile "$CA" -tls1_2 -cipher AES256-SHA
grep -E 'alert|error:' "$TMP/tls.txt" | sed 's/^/      /' | head -2
afirmar "el servidor abortó el handshake (RNF-SEG-03.4)" grep -q 'handshake failure' "$TMP/tls.txt"

paso "Cifrado fuerte: con TLS 1.2 el servidor elige un cifrado AEAD con ECDHE"
handshake "$SERVIDOR" "$HOST_WEB" -CAfile "$CA" -tls1_2
grep -E 'Cipher is|Protocol *:' "$TMP/tls.txt" | sed 's/^/      /' | head -2
afirmar "cifrado ECDHE con GCM" grep -q 'ECDHE-.*GCM' "$TMP/tls.txt"

# ------------------------------------------------------------ Core → PostgreSQL
paso "Tráfico interno: las conexiones de Core a PostgreSQL usan TLS"
sql "SELECT a.usename, s.version, s.cipher, a.client_addr IS NOT NULL AS por_red
FROM pg_stat_ssl s JOIN pg_stat_activity a USING (pid)
WHERE s.ssl AND a.usename = 'core' AND a.datname = 'core' AND a.client_addr IS NOT NULL
LIMIT 3;"
afirmar "PostgreSQL reporta sesiones TLS de Core (RNF-SEG-03.6)" sh -c "printf '%s' '$SQL_SALIDA' | grep -q 'TLSv1'"

finalizar

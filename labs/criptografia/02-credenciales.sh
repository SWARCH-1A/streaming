#!/bin/sh
# RNF-SEG-02 · Almacenamiento seguro de claves y recuperación con token de un solo uso
#
# Registra una cuenta ficticia, muestra en PostgreSQL cómo se guarda su contraseña (Argon2id),
# pide una recuperación, recibe el correo en Mailpit y usa el token dos veces: la primera
# cambia la clave, la segunda es rechazada. Al final comprueba que la sesión anterior murió.
#
# Uso:  sh labs/criptografia/02-credenciales.sh [--pausa] [--sin-color]
#   --pausa  espera Enter entre pasos (para exponer en vivo)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$DIR/lib.sh"
preparar_entorno

titulo "RNF-SEG-02" "Almacenamiento de claves y recuperación con token de un solo uso"
requisito "RNF-SEG-02.1" "El sistema debe guardar la contraseña solo como hash Argon2id con sal; nunca en claro."
requisito "RNF-SEG-02.2" "La solicitud de recuperación debe responder igual exista o no la cuenta (sin enumerar usuarios)."
requisito "RNF-SEG-02.3" "El token de recuperación debe ser aleatorio, valer 30 minutos y guardarse solo como hash SHA-256."
requisito "RNF-SEG-02.4" "El token debe poder usarse una sola vez: el segundo uso se rechaza."
requisito "RNF-SEG-02.5" "Al cambiar la clave, las sesiones y la contraseña anteriores dejan de funcionar."

MAILPIT=$(D port "$(ctr mailpit)" 8025 | head -1)
[ -n "$MAILPIT" ] || { printf 'Mailpit no está publicado en el entorno local\n' >&2; exit 3; }

# ------------------------------------------------------------------ cuenta y hash
paso "Crear una cuenta ficticia con una contraseña aleatoria"
U_HANDLE=clave_$(openssl rand -hex 3)
U_PASS="Vault-$(openssl rand -hex 9)"
CORREO=$U_HANDLE@example.test
llamar POST /api/identity/registrations \
    -d "$(jq -nc --arg h "$U_HANDLE" --arg e "$CORREO" --arg p "$U_PASS" '{handle:$h, email:$e, password:$p}')"
esperar 201 "cuenta creada"

paso "Iniciar sesión: la contraseña correcta produce un token de sesión"
llamar POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" --arg p "$U_PASS" '{login:$h, password:$p}')"
esperar 200 "sesión iniciada"
SESION_VIEJA=$(campo .accessToken)

paso "¿Qué guarda PostgreSQL? Solo el hash (parámetros, sal y resumen), no la contraseña"
sql "SELECT handle, left(password_hash, 48) || '…' AS password_hash FROM identity.accounts WHERE handle = '$U_HANDLE';"
afirmar "el hash empieza con \$argon2id\$ (RNF-SEG-02.1)" sh -c "printf '%s' '$SQL_SALIDA' | grep -q 'argon2id'"
afirmar "la contraseña en claro no aparece en la base" sh -c "! printf '%s' '$SQL_SALIDA' | grep -q '$U_PASS'"

# --------------------------------------------------------------------- recuperación
paso "Pedir la recuperación de una cuenta que NO existe"
llamar POST /api/identity/recovery-requests -d '{"email":"nadie-existe@example.test"}'
esperar 202 "respuesta idéntica para una cuenta inexistente (RNF-SEG-02.2)"
MENSAJE_AJENO=$(campo .message)

paso "Pedir la recuperación de la cuenta real"
llamar POST /api/identity/recovery-requests -d "$(jq -nc --arg e "$CORREO" '{email:$e}')"
esperar 202 "recuperación aceptada"
igual "el mensaje es el mismo que con la cuenta inexistente" "$MENSAJE_AJENO" "$(campo .message)"

paso "El correo llega a Mailpit (servidor SMTP de laboratorio)"
mensaje_listo() {
    ID_CORREO=$(curl -sS --max-time 5 "http://$MAILPIT/api/v1/messages?limit=50" 2>/dev/null |
        jq -r --arg e "$CORREO" '[.messages[] | select(any(.To[]; .Address == $e))][0].ID // empty')
    [ -n "$ID_CORREO" ]
}
nota "GET http://$MAILPIT/api/v1/messages  (bandeja de Mailpit, solo accesible desde esta máquina)"
if esperar_hasta 60 mensaje_listo; then
    curl -sS --max-time 5 "http://$MAILPIT/api/v1/message/$ID_CORREO" > "$TMP/correo.json"
    printf '\n  %s← correo recibido%s\n' "$NEG$VERDE" "$RESET"
    printf '      Para:    %s\n      Asunto:  %s\n' "$(jq -r '.To[0].Address' "$TMP/correo.json")" "$(jq -r '.Subject' "$TMP/correo.json")"
    TOKEN=$(jq -r '.Text' "$TMP/correo.json" | sed -n 's/.*reset-password#token=\([A-Za-z0-9_-]*\).*/\1/p' | head -1)
    printf '      Enlace:  %s/reset-password#token=%s…[oculto]\n' "$ORIGIN" "$(printf '%s' "$TOKEN" | cut -c1-4)"
    ok "correo con enlace de recuperación entregado"
else
    mal "el correo no llegó a Mailpit en 60 s"; finalizar
fi
igual "el token tiene 43 caracteres (256 bits en base64url)" 43 "${#TOKEN}"

paso "¿Qué guarda PostgreSQL del token? Su hash SHA-256, la vigencia y el estado de uso"
HASH=$(sha256 "$TOKEN")
nota "SHA-256 calculado aquí con el token del correo: $(printf '%s' "$HASH" | cut -c1-16)…"
sql "SELECT left(token_hash, 16) || '…' AS token_hash,
       expires_at_utc - created_at_utc AS vigencia,
       used_at_utc IS NOT NULL AS usado,
       encrypted_material IS NULL AS sin_material_temporal
FROM identity.credential_recoveries WHERE token_hash = '$HASH';"
afirmar "la base contiene el SHA-256 del token y vigencia de 00:30:00 (RNF-SEG-02.3)" \
    sh -c "printf '%s' '$SQL_SALIDA' | grep -q '00:30:00'"

# ------------------------------------------------------------------- uso del token
NUEVA="Nueva-$(openssl rand -hex 9)"
USO=$(jq -nc --arg t "$TOKEN" --arg p "$NUEVA" '{recoveryToken:$t, newPassword:$p}')

paso "Primer uso del token: cambia la contraseña"
llamar POST /api/identity/recoveries/confirm -d "$USO"
esperar 204 "contraseña cambiada con el token (RNF-SEG-02.4)"

paso "Segundo uso del mismo token: debe ser rechazado"
llamar POST /api/identity/recoveries/confirm -d "$USO"
esperar 422 "el token ya fue consumido (RNF-SEG-02.4)"

paso "Un token inventado tampoco sirve"
llamar POST /api/identity/recoveries/confirm \
    -d "$(jq -nc --arg p "$NUEVA" '{recoveryToken:"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", newPassword:$p}')"
esperar 422 "token desconocido rechazado"

paso "En la base el token quedó marcado como usado"
sql "SELECT left(token_hash, 16) || '…' AS token_hash, used_at_utc IS NOT NULL AS usado
FROM identity.credential_recoveries WHERE token_hash = '$HASH';"
afirmar "usado = t" sh -c "printf '%s' '$SQL_SALIDA' | grep -q '|  t'"

# --------------------------------------------------------------------- consecuencias
paso "La sesión anterior fue revocada"
llamar GET /api/profile/me -t "$SESION_VIEJA"
esperar 401 "la sesión previa ya no sirve (RNF-SEG-02.5)"

paso "La contraseña anterior ya no funciona"
llamar POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" --arg p "$U_PASS" '{login:$h, password:$p}')"
esperar 401 "contraseña anterior rechazada (RNF-SEG-02.5)"

paso "La contraseña nueva sí funciona"
llamar POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" --arg p "$NUEVA" '{login:$h, password:$p}')"
esperar 200 "inicio de sesión con la contraseña nueva"

finalizar

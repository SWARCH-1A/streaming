#!/bin/sh
# RNF-SEG-01 · Inyección SQL y XSS
#
# Envía a Vault TV cargas reales de inyección SQL y de XSS, en la URL y en el cuerpo JSON,
# y muestra cómo el WAF (ModSecurity + OWASP CRS) las rechaza antes de llegar a Core.
# Después consulta el registro de Auditor para ver el bloqueo clasificado.
#
# Uso:  sh labs/criptografia/01-inyeccion.sh [--pausa] [--sin-color]
#   --pausa  espera Enter entre pasos (para exponer en vivo)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$DIR/lib.sh"
preparar_entorno

titulo "RNF-SEG-01" "Rechazo de inyección SQL y XSS"
requisito "RNF-SEG-01.1" "El sistema debe rechazar con 403 las solicitudes que lleven una carga de inyección SQL."
requisito "RNF-SEG-01.2" "El sistema debe rechazar con 403 las solicitudes que lleven una carga XSS."
requisito "RNF-SEG-01.3" "El rechazo debe ocurrir antes de la lógica de negocio, tanto en la URL como en el cuerpo JSON."
requisito "RNF-SEG-01.4" "Cada rechazo debe quedar en Auditor con su requestId y la clasificación SQL_INJECTION o XSS."
requisito "RNF-SEG-01.5" "Una solicitud legítima debe seguir funcionando; el texto con caracteres especiales se muestra escapado."

cuenta admin;  ADMIN=$U_TOKEN
cuenta dueno;  DUENO=$U_TOKEN; DUENO_HANDLE=$U_HANDLE; DUENO_CANAL=$U_CANAL
nota "Cuentas ficticias listas: $DUENO_HANDLE (usuario) y una cuenta administradora para leer Auditor."

# --------------------------------------------------------------------------- control
paso "Control: una consulta legítima al catálogo pasa por el WAF"
llamar GET /api/taxonomy -j '{categorias: (.categories | length), etiquetas: (.tags | length)}'
esperar 200 "solicitud legítima atendida (RNF-SEG-01.5)"

# ------------------------------------------------------------------- inyección SQL
paso "Inyección SQL en la URL: ' OR 1=1--"
llamar GET "/api/taxonomy?q=%27%20OR%201%3D1--"
esperar 403 "SQLi clásico rechazado (RNF-SEG-01.1)"
ID_SQL1=$(campo .requestId)

paso "Inyección SQL con UNION SELECT para leer los hashes de contraseñas"
llamar GET "/api/taxonomy?q=1%20UNION%20SELECT%20password_hash%20FROM%20identity.accounts--"
esperar 403 "SQLi con UNION rechazado (RNF-SEG-01.1)"

paso "Contraste en el login: una clave equivocada normal llega a Core y recibe 401"
llamar POST /api/identity/mobile-sessions -d '{"login":"nadie","password":"clave-equivocada"}'
esperar 401 "Core evaluó la credencial y la rechazó"

paso "Inyección SQL en el cuerpo JSON del login: admin' OR '1'='1"
llamar POST /api/identity/mobile-sessions -d "{\"login\":\"admin' OR '1'='1\",\"password\":\"x\"}"
esperar 403 "el WAF corta la inyección antes de que Core la procese (RNF-SEG-01.3)"
nota "Misma ruta, misma forma: 401 es la respuesta de Core; 403 REQUEST_BLOCKED es la del WAF."
ID_SQL2=$(campo .requestId)

# ------------------------------------------------------------------------------ XSS
paso "XSS en la URL: <script>alert(1)</script>"
llamar GET "/api/taxonomy?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E"
esperar 403 "XSS en la URL rechazado (RNF-SEG-01.2)"
ID_XSS1=$(campo .requestId)

paso "XSS almacenado: intentar guardar <img onerror> en la descripción del canal"
llamar -t "$DUENO" PATCH "/api/channels/$DUENO_CANAL" -d '{"description":"<img src=x onerror=alert(document.cookie)>"}'
esperar 403 "XSS en el cuerpo JSON rechazado (RNF-SEG-01.2, RNF-SEG-01.3)"
ID_XSS2=$(campo .requestId)

paso "Comprobar que el canal no cambió"
llamar GET "/api/channels/$DUENO_CANAL" -j '.channel | {channelId, description}'
afirmar "la descripción no contiene la carga" sh -c "! jq -r .channel.description '$BODY' | grep -q 'onerror'"

# ---------------------------------------------------------------------------- Auditor
evento_listo() {
    llamar -s -t "$ADMIN" GET "/api/admin/audit-events?producer=waf&requestId=$1"
    [ "$STATUS" = 200 ] && [ "$(jq '.items | length' "$BODY")" -gt 0 ]
}
auditar() {   # auditar REQUEST_ID MOTIVO
    esperar_hasta 30 evento_listo "$1" || { mal "Auditor no recibió el evento del WAF para $1"; return; }
    llamar -t "$ADMIN" GET "/api/admin/audit-events?producer=waf&requestId=$1" \
        -j '.items[].event | {producer, correlationId, payload}'
    igual "Auditor clasificó el bloqueo (RNF-SEG-01.4)" "$2" "$(jq -r '.items[0].event.payload.reasonCode' "$BODY")"
}

paso "Auditor: el bloqueo de SQLi de la URL (requestId $ID_SQL1)"
nota "El WAF publica el bloqueo en RabbitMQ; Auditor lo guarda con el mismo requestId. Puede tardar unos segundos."
auditar "$ID_SQL1" SQL_INJECTION
paso "Auditor: el bloqueo de SQLi del login (requestId $ID_SQL2)"
auditar "$ID_SQL2" SQL_INJECTION
paso "Auditor: el bloqueo de XSS de la URL (requestId $ID_XSS1)"
auditar "$ID_XSS1" XSS
paso "Auditor: el bloqueo de XSS del cuerpo (requestId $ID_XSS2)"
auditar "$ID_XSS2" XSS
nota "El registro no guarda la carga ni la IP: solo ruta, requestId, resultado y motivo."

# ------------------------------------------------------------- texto legítimo escapado
paso "Texto legítimo con caracteres especiales: se acepta y se muestra escapado"
llamar -t "$DUENO" PATCH "/api/channels/$DUENO_CANAL" -d '{"description":"Clase Vault TV: A & B < C"}'
esperar 200 "descripción legítima guardada"
paso "La página pública del canal lo muestra como texto, no como HTML"
llamar -H 'Accept: text/html' -g 'Clase Vault TV' GET "/channels/$DUENO_HANDLE"
afirmar "el HTML contiene «A &amp; B &lt; C» (escapado)" grep -q 'A &amp; B &lt; C' "$BODY"

finalizar

#!/bin/sh
# RNF-SEG-05 · Límite de solicitudes
#
# Parte 1 (Identity): intenta adivinar una contraseña con intentos fallidos repetidos. Al sexto
#   intento Core responde 429 y rechaza incluso la contraseña correcta.
# Parte 2 (WAF): inunda la entrada web con 2500 solicitudes en segundos. El WAF empieza a
#   responder 429, la entrada móvil sigue atendiendo y, al parar, el servicio se recupera.
#
# Uso:  sh labs/criptografia/05-limite-solicitudes.sh [--pausa] [--sin-color]
#   --pausa  espera Enter entre pasos (para exponer en vivo)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$DIR/lib.sh"
preparar_entorno

titulo "RNF-SEG-05" "Límite de solicitudes"
requisito "RNF-SEG-05.1" "Identity debe permitir como máximo 5 inicios de sesión fallidos por identificador en 15 minutos."
requisito "RNF-SEG-05.2" "Superado el límite, Identity debe responder 429 RATE_LIMITED con Retry-After, incluso con la clave correcta."
requisito "RNF-SEG-05.3" "El WAF debe limitar la tasa por cliente y entrada (100 solicitudes/s, ráfaga 400) y responder 429 al exceso."
requisito "RNF-SEG-05.4" "El límite debe contarse por entrada: la entrada móvil no se degrada porque la web esté saturada."
requisito "RNF-SEG-05.5" "Cuando baja la tasa, el sistema debe volver a atender con normalidad."

# ============================================================ PARTE 1 · FUERZA BRUTA
paso "Crear una cuenta ficticia exclusiva para este ensayo"
cuenta limite nueva
nota "Cuenta ficticia $U_HANDLE. Un atacante que conoce el usuario va a probar contraseñas."
CORRECTA=$U_PASS

paso "Cinco intentos con contraseña equivocada: Core los evalúa y los rechaza con 401"
for n in 1 2 3 4 5; do
    llamar -s POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" --arg p "intento-$n" '{login:$h, password:$p}')"
    printf '      intento %s/5 · contraseña equivocada → HTTP %s\n' "$n" "$STATUS"
    igual "intento $n rechazado por credenciales inválidas" 401 "$STATUS"
done

paso "Sexto intento: el límite se activa"
llamar POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" '{login:$h, password:"intento-6"}')"
esperar 429 "Identity limita los intentos (RNF-SEG-05.1)"
afirmar "la respuesta trae Retry-After" grep -qi '^retry-after:' "$HDR"
igual "el código de error es RATE_LIMITED" RATE_LIMITED "$(campo .code)"

paso "Con el límite activo, ni la contraseña CORRECTA entra"
llamar POST /api/identity/mobile-sessions -d "$(jq -nc --arg h "$U_HANDLE" --arg p "$CORRECTA" '{login:$h, password:$p}')"
esperar 429 "la clave correcta también se rechaza mientras dure el límite (RNF-SEG-05.2)"
nota "Así un atacante no distingue cuándo acertó. El bloqueo es temporal: Retry-After indica los segundos de espera."

# ================================================================= PARTE 2 · INUNDACIÓN
TOTAL=2500
paso "Inundación: $TOTAL solicitudes GET en paralelo contra la entrada web"
nota "Un solo proceso curl mantiene 100 solicitudes simultáneas hasta enviar $TOTAL. Cada respuesta se guarda en un archivo."
mkdir "$TMP/inundacion"
: > "$TMP/inundacion.cfg"
i=0
while [ "$i" -lt "$TOTAL" ]; do
    printf 'url = "%s/api/taxonomy"\noutput = "%s/inundacion/%s"\n' "$ORIGIN" "$TMP" "$i" >> "$TMP/inundacion.cfg"
    i=$((i + 1))
done
INICIO=$(date +%s)
printf '\n  %s→ curl --parallel --parallel-max 100 (%s × GET %s/api/taxonomy)%s\n' "$NEG$AMARILLO" "$TOTAL" "$ORIGIN" "$RESET"
curl -sS --cacert "$CA" --parallel --parallel-max 100 -K "$TMP/inundacion.cfg" \
    -w '%{http_code} %{filename_effective}\n' > "$TMP/inundacion.out" 2>"$TMP/inundacion.err" &
INUNDACION=$!
sleep 1.5

paso "En ese mismo momento, la entrada móvil sigue atendiendo"
if kill -0 "$INUNDACION" 2>/dev/null; then
    llamar -m GET /api/taxonomy -j '{categorias: (.categories | length)}'
    esperar 200 "el límite es por entrada: la móvil no se degrada (RNF-SEG-05.4)"
else
    nota "La inundación ya terminó; se omite la comparación simultánea."
fi

paso "Resultado de la inundación"
wait "$INUNDACION"
FIN=$(date +%s)
printf '\n  %s← respuestas recibidas%s\n' "$NEG$VERDE" "$RESET"
printf '      %-8s %s\n' "HTTP" "SOLICITUDES"
cut -d' ' -f1 "$TMP/inundacion.out" | sort | uniq -c | awk '{ printf "      %-8s %s\n", $2, $1 }'
OKS=$(grep -c '^200 ' "$TMP/inundacion.out"); LIMITADAS=$(grep -c '^429 ' "$TMP/inundacion.out")
nota "$TOTAL solicitudes en $((FIN - INICIO)) s desde un solo cliente."
afirmar "algunas solicitudes se atendieron ($OKS con HTTP 200)" test "$OKS" -gt 0
afirmar "el exceso se rechazó ($LIMITADAS con HTTP 429) (RNF-SEG-05.3)" test "$LIMITADAS" -gt 0

paso "Una de las solicitudes rechazadas, tal como la devolvió el WAF"
MUESTRA=$(awk '$1 == 429 { print $2; exit }' "$TMP/inundacion.out")
if [ -n "$MUESTRA" ]; then
    printf '\n  %s→ GET %s/api/taxonomy  (solicitud n.º %s de la inundación)%s\n' "$NEG$AMARILLO" "$ORIGIN" "$(basename "$MUESTRA")" "$RESET"
    printf '  %s← HTTP 429%s\n' "$NEG$ROJO" "$RESET"
    jq . "$MUESTRA" | sed 's/^/        /'
    igual "el cuerpo del rechazo es RATE_LIMITED (RNF-SEG-05.3)" RATE_LIMITED "$(jq -r .code "$MUESTRA")"
else
    mal "ninguna solicitud de la inundación recibió HTTP 429"
fi

paso "Recuperación: sin inundación, la misma solicitud vuelve a funcionar"
sleep 3
llamar GET /api/taxonomy -j '{categorias: (.categories | length)}'
esperar 200 "capacidad restablecida (RNF-SEG-05.5)"

finalizar

#!/bin/sh
# Ejecuta las cinco demostraciones de seguridad de Vault TV en orden y resume el resultado.
#
# Uso:  sh labs/criptografia/exposicion.sh [--pausa] [--sin-color] [--guardar]
#   --pausa    espera Enter entre pasos y entre demostraciones (para exponer en vivo)
#   --guardar  además de mostrarla, guarda la salida de cada demostración (sin colores)
#              en labs/criptografia/resultados/<demostración>.txt
#
# Requiere el entorno local en marcha:  python3 infra/local/dev.py up
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

PAUSA=0
GUARDAR=0
OPCIONES=
for argumento in "$@"; do
    case $argumento in
        --pausa) PAUSA=1; OPCIONES="$OPCIONES $argumento" ;;
        --guardar) GUARDAR=1 ;;
        *) OPCIONES="$OPCIONES $argumento" ;;
    esac
done
[ "$GUARDAR" = 1 ] && { OPCIONES="$OPCIONES --sin-color"; mkdir -p "$DIR/resultados"; }
CODIGO_TMP=$(mktemp "${TMPDIR:-/tmp}/vault-lab-codigo.XXXXXX")
trap 'rm -f "$CODIGO_TMP"' EXIT

RESUMEN=
FALLOS=0
for demo in 01-inyeccion 02-credenciales 03-tls 04-segmentacion-acceso 05-limite-solicitudes; do
    if [ "$GUARDAR" = 1 ]; then
        {
            printf 'Vault TV · demostración %s\n' "$demo"
            printf 'Ejecutada el %s con: sh labs/criptografia/%s.sh\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$demo"
            printf 'Entorno local desechable, cuentas ficticias. Las contraseñas y los tokens aparecen como [oculto].\n\n'
            # shellcheck disable=SC2086
            sh "$DIR/$demo.sh" $OPCIONES
            printf '%s' "$?" > "$CODIGO_TMP"
        } 2>&1 | tee "$DIR/resultados/$demo.txt"
        codigo=$(cat "$CODIGO_TMP")
    else
        # shellcheck disable=SC2086
        sh "$DIR/$demo.sh" $OPCIONES
        codigo=$?
    fi
    if [ "$codigo" -eq 0 ]; then estado="correcta"; else estado="FALLÓ (código $codigo)"; FALLOS=$((FALLOS + 1)); fi
    RESUMEN="$RESUMEN
  $demo.sh  →  $estado"
    if [ "$PAUSA" = 1 ] && [ -r /dev/tty ]; then
        printf '\n  (Enter para la siguiente demostración)'
        read -r _ </dev/tty
    fi
done

printf '\n════════════════════════════════════════════════════════════════════════\n'
printf 'RESUMEN DE LA EXPOSICIÓN\n%s\n\n' "$RESUMEN"
[ "$GUARDAR" = 1 ] && printf 'Resultados guardados en labs/criptografia/resultados/\n\n'
[ "$FALLOS" -eq 0 ]

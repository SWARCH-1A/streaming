# A2 · verificación del candidato `66062d7`

**Resultado:** PASS local. 27/27 muestras consistentes: 12 con caché apagada, 12 con caché caliente y 3 primeros accesos en frío. No hubo errores HTTP, errores de contenido ni respuestas 429 en las mediciones válidas.

| Usuarios virtuales | Reducción mediana de lecturas SQL | Meta ≥50 % |
|---:|---:|:---:|
| 1 | 89,74 % | PASS |
| 3 | 96,01 % | PASS |
| 5 | 96,61 % | PASS |
| 10 | 97,09 % | PASS |

Cada acceso en frío produjo una solicitud válida y una lectura SQL. `comparison.json`, `levels.csv`, `runs.csv` y las carpetas por medición conservan los datos originales.

## Entorno y límites

- SHA de aplicación: `66062d797e78b6ab799f566edd0ccba458d00e55`; dos Gateways y Core en Docker local; generador y servicios compartieron anfitrión.
- Generador: macOS arm64, k6 v2.4.0. Las cifras absolutas de RPS y p95 no sustituyen la serie Linux/nube ni A1 con dos equipos.
- `series.json` marca `dirty: true`: los cambios temporales del arnés solo aislaron nombre de proyecto, rutas de estado, nombres de imagen y rangos IPAM de Docker; no cambiaron el código de aplicación.
- El proceso k6 de macOS no tomó la CA de `SSL_CERT_FILE`; solo el generador de carga usó `--insecure-skip-tls-verify`. Antes de medir, el host validó HTTPS con la CA del ensayo. Esta serie evalúa caché/SQL, no el rechazo de certificados.

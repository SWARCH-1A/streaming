# Arnés de rendimiento AWS P4

Ejecutar desde la raíz del repositorio con AWS CLI, Terraform y SSH configurados
según [infra/cloud](../../infra/cloud/README.md). La
[metodología y criterios](../../docs/p4/README.md) distinguen curvas, cuotas,
transporte HLS y reproducción decodificada.

## Perfil de entrega abreviado

A1 ya conserva sus tres repeticiones originales. A2 usa ocho puntos pareados,
una ronda; SSR y la mezcla Chat/HLS usan cinco niveles de dos minutos. El
[resultado publicado](../../docs/p4/resultados.md) separa lo ejecutado de lo omitido.

```sh
python3 infra/cloud/power.py start
python3 labs/p4-cloud/run.py a2 --a2-repeats 1
python3 labs/p4-cloud/media.py
python3 labs/p4-cloud/fast.py --until "$FIN_MEDICIONES_UTC"
```

`FIN_MEDICIONES_UTC` es un ISO UTC con zona, por ejemplo `2026-12-15T01:02:00+00:00`.
La campaña abreviada espera la aceptación Media, ejecuta SSR y cinco pares
Chat/HLS, y solo inicia controles de Firefox/nominal si queda el tiempo reservado.
Los pares Chat/HLS son carga integrada y comparten WAF/Gateway; no se interpretan
como mediciones aisladas de capacidad. El cierre del arnés detiene sus publicadores.

A1 se reproduce con `run.py a1` y conserva ventanas de 60 s. La variante extendida
A2 usa `--a2-repeats 3`; no mezclarla con la selección abreviada. No ejecutar
clientes auxiliares de Catálogo durante A2 ni Discovery desde el generador en A1.

Las entradas genéricas curves.py, chat_curve.py, hls_curve.py, browser_curve.py,
nominal.py y campaign.py permiten protocolos más largos. No son el alcance ejecutado
por la entrega de una hora. La ejecución real se acredita mediante sus JSON, no por
la existencia de esos scripts. Los puntos son trabajos desacoplados de SSH con
UUID y flock; sus resultados quedan en AWS ante un corte del operador.

`clients.py` configura exclusivamente las IP secundarias ya gestionadas por
Terraform en el generador AWS. No toca el PC. La población real de IP queda en
la configuración de las curvas; A1/A2 conservan una sola dirección primaria.

El arnés rearma una parada a las seis horas; eso limita inactividad, no el costo
monetario ni la suma de fases. Finalizar la sesión con power.py stop conserva
los discos. El procedimiento de encendido de la demo está en infra/cloud.

`p3/k6` y Firefox reutilizan los flujos P3. Las consultas se copian desde
contracts/generated; no se mantiene otra definición de contrato. Firefox se
construye en AWS, verifica TLS y mide fotogramas reales. El transporte HLS no
equivale a reproducción decodificada.

## Gráficas

```sh
python3 -m venv /tmp/vaulttv-p4-analysis
/tmp/vaulttv-p4-analysis/bin/pip install matplotlib==3.10.9
MPLCONFIGDIR=/tmp/vaulttv-mpl /tmp/vaulttv-p4-analysis/bin/python labs/p4-cloud/figures.py
```

Lee `test-results/p4-cloud` y exporta PNG/SVG a `assets/p4`. Las gráficas muestran
mediana y rango de las repeticiones disponibles; un punto sin repeticiones no
produce una banda de incertidumbre ficticia. Se conservan CSV/JSON para comprobar
conteos, duración, percentiles y recursos. Los conteos crudos permanecen separados
de las tasas normalizadas por minuto.

Los resultados locales están ignorados por Git. Publicar únicamente las métricas
pertinentes y sanitizadas; nunca copiar `.state`, fixtures privados, claves de
ingesta, cookies, archivos de credenciales, logs ni perfiles Firefox.

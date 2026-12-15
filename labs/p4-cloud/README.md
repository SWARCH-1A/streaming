# Arnés de rendimiento AWS P4

Ejecutar desde la raíz del repositorio con AWS CLI, Terraform y SSH configurados
según [infra/cloud](../../infra/cloud/README.md). La
[metodología y criterios](../../docs/p4/README.md) distinguen curvas, cuotas,
transporte HLS y reproducción decodificada.

```sh
python3 infra/cloud/power.py start
python3 labs/p4-cloud/run.py pilot
python3 labs/p4-cloud/run.py a1
python3 labs/p4-cloud/run.py a2
python3 labs/p4-cloud/campaign.py
```

`campaign.py --wait-a2` espera el marcador de finalización de A2 antes de iniciar
los fixtures o cualquier carga nueva. No ejecutar clientes auxiliares de Catálogo
durante A2 ni de Discovery desde el generador durante A1. La serie A1 implementada
conserva ventanas de 60 s; A2 y las curvas posteriores usan 120 s por punto.

La campaña comprueba fallback/frescura de la caché, el pool Media y VOD de una
reconexión, las curvas HTTP importantes, Chat, HLS, Firefox y la mezcla nominal
de diez minutos. Las fases y puntos completos se reconocen por sus JSON. Los
trabajos remotos usan UUID y flock; se consultan resultados persistidos antes
de repetir su inicio. Un error conserva los resultados y detiene los publicadores
propios. Reejecutar la campaña reanuda fases completas y restablece fuentes si
fuera necesario; revisar primero el error funcional o de infraestructura.

La campaña rearma una parada de seis horas al iniciar cada fase, para que una
serie larga no se interrumpa en la mitad. Esa protección no limita a seis horas
la suma de todas las fases. Al finalizar se deben comprobar los servicios y
apagar el entorno con power.py stop para conservar discos y evitar cómputo ocioso.

Las curvas también tienen entradas independientes:

```sh
python3 labs/p4-cloud/curves.py --flows ssr-channel gateway-channel taxonomy login vod-segment
python3 labs/p4-cloud/chat_curve.py
python3 labs/p4-cloud/hls_curve.py
python3 labs/p4-cloud/browser_curve.py
python3 labs/p4-cloud/nominal.py
```

Requieren el fixture privado y cinco emisiones activas preparados por la campaña.
`clients.py` configura exclusivamente las IP secundarias ya gestionadas por
Terraform sobre la interfaz del generador AWS. No toca el PC. Su número queda
en la configuración de cada curva; los puntos de A1/A2 no usan esas direcciones.

`p3/k6` y el controlador Firefox de `p3/video` reutilizan los flujos del arnés P3.
Las consultas se copian al generador desde `contracts/generated`; no se mantiene
otra definición de contrato. El contenedor de Firefox se construye en AWS, con
Playwright/Firefox y la CA de ensayo; no omite la verificación TLS. Las medidas
del primer fotograma son del navegador real, no estimaciones desde un GET HLS.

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

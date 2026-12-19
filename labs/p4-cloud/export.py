#!/usr/bin/env python3
"""Publish whitelisted measured metrics, resource summaries and a readable report; never logs or fixtures."""
from collections import defaultdict
import csv
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[2]
RAW=ROOT/'test-results/p4-cloud'
OUT=ROOT/'docs/p4/evidencia'


def read(path):return json.loads(path.read_text())
def save(path,value):path.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n')


def table(path,rows,fields):
    with path.open('w') as stream:
        writer=csv.DictWriter(stream,fields,extrasaction='ignore');writer.writeheader()
        writer.writerows({k:(json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v) for k,v in row.items() if k in fields} for row in rows)


def number(v,places=2):return '—' if v is None else f'{v:,.{places}f}'.translate(str.maketrans({',':'.','.':','}))


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    report=['# Resultados reales P4 · AWS','',
        'Perfil abreviado acordado para la entrega: puntos de dos minutos y selección de componentes importantes. '
        'A1 conserva las ventanas de un minuto anteriores. Los valores siguientes provienen de respuestas reales; '
        'no son capacidades estimadas desde el tamaño de las máquinas.','',
        'Aplicación `f715bbb2d3884f4f6c6f6460f000c49157f528c5`, ocho m7i-flex.large '
        '(2 vCPU/8 GiB cada una): siete nodos de aplicación y un generador AWS separado. '
        '[Metodología](README.md), [arranque de la demo](../../infra/cloud/README.md) y [costo](costos.md).','']
    app=read(ROOT/'infra/cloud/.state/images.json')
    save(OUT/'imagenes.json',dict(source_sha=app['source_sha'],images={name:{k:value[k] for k in ('service','tag','digest')} for name,value in app['images'].items()}))
    save(OUT/'entorno.json',dict(application_sha=app['source_sha'],hardware='8 x m7i-flex.large, 2 vCPU/8 GiB; us-east-2a',
        generator='load-http',published_images=len(app['images']),
        scripts_sha256={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT/'labs/p4-cloud').rglob('*')) if p.is_file() and p.suffix in ('.py','.js','.mjs')},
        caveat='Application images are frozen. The operator harness evolved during preparation; script hashes identify the delivered harness, not a claim that every historical orchestration byte was identical.'))

    a1=read(RAW/'A1/runs.json');comparison=read(RAW/'A1/comparison.json')
    for row in a1:row.update(offered_per_minute=row['tasa']*60,valid_per_minute=row['completas_por_s']*60)
    table(OUT/'a1.csv',a1,['replicas','repeticion','offered_per_minute','valid_per_minute','p95_ms','error_pct','gateway','gateway_2','descartadas'])
    save(OUT/'a1-comparacion.json',comparison)
    report+=['## A1 · Balanceo Gateway','',
        '18 mediciones, tres repeticiones. El reparto con dos Gateways se mantuvo cerca de 50/50. '
        'La capacidad útil bajo el criterio A1 (errores <1 %) fue **600 respuestas completas/minuto** '
        'con una y dos réplicas: mejora **0 %**, por debajo de la meta de 15 %. '
        'Los parciales coinciden con HTTP 429 de Discovery, cuya cuota compartida es 600/min.','',
        'El último nivel ensayado con **0 % de errores fue 480/min**; a 600/min hubo una respuesta parcial '
        'entre aproximadamente 601 intentos por minuto. A 720/min el error fue aproximadamente 16,8 %. '
        'Se distingue ese primer error del criterio A1 de tolerancia <1 % y de la saturación de CPU.','',
        '![A1](../../assets/p4/a1.png)','', '[CSV](evidencia/a1.csv) · [Comparación](evidencia/a1-comparacion.json)','']

    selection=read(RAW/'A2/selection.json')
    a2=[read(p) for p in (RAW/'A2').glob('*/row.json') if read(p)['case'] in selection['selected']]
    table(OUT/'a2.csv',a2,['mode','vus','repeat','duration_s','requests','valid','valid_rps','p95_ms','error_rate','sql_snapshot','sql_version','sql_per_valid','hit_rate','consistent'])
    report+=['## A2 · Caché del Catálogo','',
        'Ocho puntos principales: caché apagada/caliente con 1, 5, 10 y 25 VU; **120 s por punto**, '
        '30 s de calentamiento y una repetición pareada. Se retiraron las repeticiones adicionales '
        'por el plazo solicitado. La lectura fría y una repetición suplementaria permanecen separadas en los datos privados.','',
        '| VU | Válidas/min apagada → caliente | p95 ms apagada → caliente | SQL/válida apagada → caliente | Reducción SQL |',
        '| ---: | ---: | ---: | ---: | ---: |']
    comparisons=[]
    for vus in sorted({r['vus'] for r in a2}):
        off=next(r for r in a2 if r['vus']==vus and r['mode']=='off');hot=next(r for r in a2 if r['vus']==vus and r['mode']=='hot')
        reduction=100*(1-hot['sql_per_valid']/off['sql_per_valid'])
        comparisons.append(dict(vus=vus,reduction_percent=reduction,off_sql_per_valid=off['sql_per_valid'],hot_sql_per_valid=hot['sql_per_valid']))
        report.append(f"| {vus} | {number(off['valid_rps']*60,0)} → {number(hot['valid_rps']*60,0)} | {number(off['p95_ms'])} → {number(hot['p95_ms'])} | {number(off['sql_per_valid'],4)} → {number(hot['sql_per_valid'],4)} | {number(reduction)} % |")
    save(OUT/'a2-comparacion.json',dict(selected_points=len(a2),consistent=all(r['consistent'] for r in a2),comparisons=comparisons))
    report+=['','Se cuentan consultas de snapshot y de versión. La meta SQL es ≥50 %; '
        'no se interpreta una reducción de SQL como una mejora automática de latencia. '
        'Este rango compara la caché; no demuestra una rodilla de capacidad del Catálogo.','',
        '![A2](../../assets/p4/a2.png)','', '[CSV](evidencia/a2.csv) · [Comparación](evidencia/a2-comparacion.json)','']

    paths=[('SSR','curves/ssr-channel','offered','VU','ssr-channel.png'),
           ('Chat integrado','chat','readers','lectores','chat.png'),
           ('HLS · transporte aislado','hls','viewers','clientes HLS','media-transporte.png')]
    resources=[]
    for title,relative,load_key,unit,figure in paths:
        folder=RAW/relative
        if not (folder/'runs.json').exists():continue
        rows=sorted(read(folder/'runs.json'),key=lambda r:r[load_key])
        if relative=='chat':
            for r in rows:
                if not r.get('delivered'):
                    for key in ('p50_ms','p95_ms','p99_ms'):r[key]=None
        fields=[load_key,'repeat','measured_s','seconds','requests','valid','valid_per_minute','p50_valid_ms','p95_valid_ms','p99_valid_ms',
                'p50_ms','p95_ms','p99_ms','error_pct','delivery_error_pct','http_429','dropped','sent','delivered_per_minute',
                'missing_ack','missing_delivery','duplicates','transport_errors','generator_late','leases','lease_errors','stalls','mbps',
                'generator_cpu_percent','generator_host_busy_percent','client_ip_count','integrated_stage','concurrent_chat_readers','concurrent_hls_viewers','statuses']
        table(OUT/(folder.name+'.csv'),rows,fields)
        def error(r):return r.get('error_pct',r.get('delivery_error_pct',0))
        bad=sorted(r[load_key] for r in rows if error(r)>0)
        good=sorted(r[load_key] for r in rows if error(r)==0 and (not bad or r[load_key]<bad[0]))
        seconds=rows[0].get('seconds',rows[0].get('measured_s',120))
        report+=['## '+title,'',f'{len(rows)} puntos de carga, {seconds} segundos por escalón.']
        if bad and good:report.append(f'**Último 0 % → primer error: {good[-1]} → {bad[0]} {unit}.**')
        elif not bad:report.append('**No aparecieron errores en los niveles ejecutados; no se inventa un umbral fuera del rango medido.**')
        else:report.append('Hubo errores desde el menor nivel ensayado; no se obtuvo un punto estable que acote la rodilla.')
        if relative=='chat':
            report.append('Chat se midió con HLS simultáneo. Hubo rechazos STREAMING_UNAVAILABLE y CHAT_READ_ONLY; las entregas faltantes respecto a lo ofrecido incluyen mensajes no aceptados, no demuestran pérdida de mensajes confirmados. Sin entregas, el percentil es indefinido. No es capacidad aislada de Chat.')
        elif relative=='hls':
            report.append('Se repitió la curva HLS por separado con el cliente corregido, en cinco escalones de 60 s para respetar el plazo. Los intentos iniciales que releían la ventana anterior se conservaron privados y se excluyeron de esta curva; no se interpretan como saturación del servidor.')
        report+=['','| Carga | Rendimiento | p95 ms | Error % | CPU generador % |','| ---: | ---: | ---: | ---: | ---: |']
        for r in rows:
            throughput=(number(r['valid_per_minute'],0)+' válidas/min' if 'valid_per_minute' in r else
                        number(r['delivered_per_minute'],0)+' entregas/min' if 'delivered_per_minute' in r else number(r.get('mbps'))+' Mbit/s')
            report.append(f"| {r[load_key]} | {throughput} | {number(r.get('p95_valid_ms',r.get('p95_ms')))} | {number(error(r))} | {number(r.get('generator_host_busy_percent'))} |")
            resource_file=folder/r['id']/'resources.json'
            if resource_file.exists():
                by_service=defaultdict(list)
                start=r.get('measured_start_epoch_ms',0)/1000
                for sample in read(resource_file):
                    if start and not start<=sample['epoch']<=start+120:continue
                    by_service[sample.get('Name','unknown')].append(sample)
                for name,samples in by_service.items():
                    cpu=sorted(float(v['CPUPerc'].rstrip('%')) for v in samples)
                    memory=[float(v['MemPerc'].rstrip('%')) for v in samples]
                    resources.append(dict(scenario=title,load=r[load_key],service=name,samples=len(cpu),cpu_median_percent=statistics.median(cpu),
                        cpu_p95_percent=cpu[min(len(cpu)-1,int(.95*(len(cpu)-1)))],cpu_peak_percent=max(cpu),memory_peak_percent=max(memory)))
        report+=['',f'![{title}](../../assets/p4/{figure})','',f'[CSV](evidencia/{folder.name}.csv)','']
    if resources:table(OUT/'recursos.csv',resources,list(resources[0]))
    initial=RAW/'hls-client-original.json'
    if initial.exists():
        excluded=read(initial)
        excluded['points']=[{k:r.get(k) for k in ('viewers','seconds','errors','stalls','mbps')} for p in (RAW/'hls-initial-client').glob('*/row.json') for r in [read(p)]]
        save(OUT/'hls-cliente-inicial-excluido.json',excluded)

    report+=['## MediaMTX, reconexión y grabación','']
    for name in ('media-pool','media-vod','media-vod-decoded'):
        path=RAW/(name+'.json')
        if path.exists():save(OUT/(name+'.json'),read(path))
    pool=read(RAW/'media-pool.json');decoded=read(RAW/'media-vod-decoded.json')
    report+=[f"Seis fuentes RTMPS reales se repartieron **3/3**. Tras drenar el origen 0, una reconexión cambió al origen 1 preservando sessionId, observada en **{number(pool['reconnect_seconds'])} s**. "
        'Se verificaron HLS de las seis fuentes y un VOD con ambas generaciones; '
        +', '.join(f"generación {v['source_generation']}: {v['decoded_frames']} fotogramas decodificados" for v in decoded['generations'])+'.','',
        'La decodificación comprueba segmentos confirmados de cada generación; el timeline se valida aparte. '
        'No se confunde con un ensayo completo de navegación/seek a través de todas las discontinuidades. '
        'Ambos MediaMTX comparten host y volumen con Recorder: no se acreditó tolerancia a la pérdida de ese host.','']
    if (RAW/'browser/runs.json').exists():
        rows=read(RAW/'browser/runs.json');table(OUT/'firefox.csv',rows,['players','seconds','started','p50_ms','p95_ms','p99_ms','accepted','generator_host_busy_percent','http_429','scope'])
        report+=['## Firefox · control decodificado','',
            'Se conserva por separado del transporte HLS. '+ '; '.join(f"{r['players']} reproductor(es), {r['started']} con primer fotograma, p95 {number(r['p95_ms'])} ms" for r in rows)+'.','',
            'No se ejecutó una aceptación de cien reproductores Firefox decodificados.','']
    if (RAW/'nominal/latest.json').exists():
        latest=read(RAW/'nominal/latest.json');summary=read(RAW/'nominal'/latest['case']/'summary.json')
        results=summary['results'];compact={}
        for name,value in results.items():
            if name=='hls-100':compact[name]={k:value.get(k) for k in ('viewers','seconds','requests','errors','segments','bytes','stalls','leases','lease_errors','p95_ms','generator_active_busy_percent')}
            else:compact[name]={'metrics':{key:item['values'] for key,item in value.get('metrics',{}).items() if key.startswith(('api_','chat_','functional_errors','dropped_iterations'))}}
        save(OUT/'nominal.json',compact)
        report+=['## Mezcla nominal de diez minutos','',
            'Se ejecutaron API, Chat y cien clientes HLS de transporte en paralelo durante 600 segundos. '
            'Los conteos, fallos y percentiles por endpoint/flujo están en [nominal.json](evidencia/nominal.json). '
            'Cien clientes de transporte no equivalen a cien reproductores decodificados.','']
    else:report+=['## Alcance recortado','',
            'No se inició la mezcla nominal continua de diez minutos dentro del plazo. '
            'Los cinco escalones integrados de dos minutos no se presentan como esa aceptación.','']
    recovery=RAW/'recovery.json'
    if recovery.exists():
        save(OUT/'arranque.json',read(recovery));report+=['## Arranque y operación','',
            'El ensayo de apagado/encendido y las comprobaciones posteriores se conservan en [arranque.json](evidencia/arranque.json).','']
    report+=['## Límites y trazabilidad','',
        'La entrega prioriza las curvas anteriores. Se retiraron las repeticiones extra de A2 y '
        'los barridos independientes de login, Taxonomía, segmentos VOD e ingesta hasta el cupo máximo. '
        'Las verificaciones funcionales no se cuentan como curvas de capacidad. '
        '[Métricas de recursos](evidencia/recursos.csv) · [Imágenes por digest](evidencia/imagenes.json) · [Entorno](evidencia/entorno.json).','',
        'El presupuesto base de ocho nodos, discos e IPv4 es aproximadamente **USD 5,16 por seis horas**, '
        'antes de ECR y transferencia adicional. No se consultó el saldo real de Billing. '
        'El generador y los servidores están en la misma zona y las cargas usan tráfico privado.','']
    (ROOT/'docs/p4/resultados.md').write_text('\n'.join(report))
    print('Published sanitized evidence and results:',len(a1),'A1 points;',len(a2),'selected A2 points')


if __name__=='__main__':main()

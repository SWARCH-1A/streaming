#!/usr/bin/env python3
"""Publication figures from actual point summaries and server samples, without synthetic points."""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import statistics

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

COLORS=['#1764c0','#dc821a','#167f68','#a23ca0','#b73548']
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,
                    'axes.spines.right':False,'axes.titleweight':'bold'})


def read(path):return json.loads(path.read_text())


def series(ax,rows,x,y,label,color=COLORS[0],scale=1):
    groups=defaultdict(list)
    for r in rows:
        if isinstance(r.get(y),(float,int)):groups[r[x]].append(r[y]*scale)
    if not groups:return
    xs=sorted(groups);ys=[statistics.median(groups[v]) for v in xs]
    ax.plot(xs,ys,'o-',color=color,label=label,linewidth=1.8,markersize=4)
    ax.fill_between(xs,[min(groups[v]) for v in xs],[max(groups[v]) for v in xs],color=color,alpha=.13)


def canvas(title,xlabel):
    fig,axes=plt.subplots(2,2,figsize=(12,7.6),layout='constrained')
    fig.suptitle(title,fontsize=17,weight='bold')
    for ax in axes.flat:
        ax.grid(alpha=.2);ax.set_xlabel(xlabel)
    return fig,axes


def export(fig,output,footnote):
    for ax in fig.axes:ax.set_ylim(bottom=0)
    fig.supxlabel(footnote,fontsize=9)
    output.parent.mkdir(parents=True,exist_ok=True)
    fig.savefig(output.with_suffix('.png'),dpi=180)
    fig.savefig(output.with_suffix('.svg'))
    svg=output.with_suffix('.svg')
    svg.write_text('\n'.join(line.rstrip() for line in svg.read_text().splitlines())+'\n')
    plt.close(fig)


def resource_cpu(folder,row,service):
    path=folder/row['id']/'resources.json'
    if not path.exists():return None
    values=[]
    for sample in read(path):
        if sample.get('Name')=='streaming-local-'+service+'-1':
            try:values.append(float(sample['CPUPerc'].rstrip('%'))/2)
            except (KeyError,ValueError):pass
    return float(np.percentile(values,95)) if values else None


def knee(ax,record):
    lo,hi=record.get('last_accepted_before_failure'),record.get('first_rejected')
    if lo is not None and hi is not None and hi>lo:
        ax.axvspan(lo,hi,color='#dc821a',alpha=.12)
    if hi is not None:ax.axvline(hi,color='#ac6515',linestyle=':',linewidth=1)


def a1(root,output):
    path=root/'A1/runs.json'
    if not path.exists():return
    rows=[dict(r,tasa_min=r['tasa']*60) for r in read(path)]
    fig,a=canvas('A1 · Explorar · una y dos réplicas Gateway','Solicitudes ofrecidas por minuto')
    for replicas,color in ((1,COLORS[0]),(2,COLORS[1])):
        group=[r for r in rows if r['replicas']==replicas]
        label=f'{replicas} Gateway'+('s' if replicas==2 else '')
        for ax,key in ((a[0,0],'p95_ms'),(a[0,1],'completas_por_s'),(a[1,0],'error_pct')):
            series(ax,group,'tasa_min',key,label,color,60 if key=='completas_por_s' else 1)
    a[0,0].set(title='Latencia HTTP',ylabel='p95 (ms)');a[0,0].legend(frameon=False)
    a[0,1].set(title='Rendimiento útil',ylabel='Respuestas completas/min')
    a[1,0].set(title='Fallos funcionales (incluye HTTP 200 parcial)',ylabel='Errores (%)')
    a[1,0].axhline(1,color='#555',linestyle=':',linewidth=1)
    group=[dict(r,first=100*r['gateway']/max(1,r['gateway']+r['gateway_2'])) for r in rows if r['replicas']==2]
    series(a[1,1],group,'tasa_min','first','Gateway 1',COLORS[0]);a[1,1].axhline(50,color='#555',linestyle=':')
    a[1,1].set(title='Reparto con dos réplicas',ylabel='Tráfico observado en Gateway 1 (%)',ylim=(0,100))
    for ax in (a[0,1],a[1,0]):ax.axvspan(480,600,color=COLORS[1],alpha=.12)
    repeats=sorted({r['repeticion'] for r in rows})
    export(fig,output,f'{len(rows)}/18 puntos · rondas presentes {repeats} · 60 s/punto · mediana y rango entre corridas\n'
           'Banda 480–600/min: último nivel con 0 % de error a primer nivel con error. Cuota Discovery 600/min; no es saturación de CPU.')


def a2(root,output):
    folder=root/'A2';rows=[read(p) for p in folder.glob('*/row.json')]
    if not rows:return
    selection=read(folder/'selection.json') if (folder/'selection.json').exists() else None
    if selection:rows=[r for r in rows if r['case'] in selection['selected']]
    expected=8 if selection else 27
    state=' · SERIE EN CURSO' if len(rows)<expected else ' · SERIE ABREVIADA' if selection else ''
    fig,a=canvas('A2 · Catálogo · caché apagada y caliente'+state,'Usuarios virtuales · pausa 500 ms')
    for mode,label,color in (('off','Apagada',COLORS[0]),('hot','Caliente',COLORS[2])):
        group=[r for r in rows if r['mode']==mode and r['consistent']]
        for ax,key in ((a[0,0],'p95_ms'),(a[0,1],'valid_rps'),(a[1,0],'sql_per_valid'),(a[1,1],'hit_rate')):
            series(ax,group,'vus',key,label,color,100 if key=='hit_rate' else 60 if key=='valid_rps' else 1)
    a[0,0].set(title='Latencia HTTP',ylabel='p95 (ms)');a[0,0].legend(frameon=False)
    a[0,1].set(title='Rendimiento útil',ylabel='Catálogos válidos/min')
    a[1,0].set(title='Trabajo de PostgreSQL',ylabel='SQL snapshot + versión / respuesta válida')
    a[1,1].set(title='Efectividad de caché',ylabel='Aciertos (%)',ylim=(0,100))
    export(fig,output,f'{len(rows)}/{expected} puntos · '+('una repetición pareada' if selection else 'mediana y rango')+' · 120 s/punto de carga · dos Gateways\n'
           'Solo corridas con contadores consistentes. Caché privada TLS/ACL; se conserva la validación de contenido, orden y versión.')


def curves(root,output):
    names={'edge-static':'Entrada WAF/Caddy y ruta estática','ssr-channel':'Web SSR · página de canal',
           'gateway-channel':'Gateway · agregado de canal','taxonomy':'Core · Taxonomía',
           'discovery':'Core · Discovery','login':'Core · inicio de sesión',
           'stream':'Streaming · estado público','hls-manifest':'Media · manifiestos HLS','vod-segment':'VOD · segmentos con Range'}
    services={'ssr-channel':'web','gateway-channel':'gateway','taxonomy':'core','discovery':'core',
              'login':'core','stream':'live','hls-manifest':'media-server','vod-segment':'vod','edge-static':'web'}
    for folder in sorted((root/'curves').glob('*')):
        if not (folder/'runs.json').exists():continue
        rows=read(folder/'runs.json');record=read(folder/'knee.json')
        bad=sorted(r['offered'] for r in rows if r['error_pct']>0)
        good=sorted(r['offered'] for r in rows if r['error_pct']==0 and (not bad or r['offered']<bad[0]))
        record.update(last_accepted_before_failure=good[-1] if good else None,first_rejected=bad[0] if bad else None)
        factor=60 if rows[0]['unit']=='req/s' else 1
        rows=[dict(r,display_load=r['offered']*factor) for r in rows]
        display_record={k:(v*factor if k in ('last_accepted_before_failure','first_rejected') and v is not None else v) for k,v in record.items()}
        fig,a=canvas(names.get(folder.name,folder.name),'Carga ofrecida ('+('solicitudes/min' if factor==60 else rows[0]['unit'])+')')
        for key,label,color in (('p50_valid_ms','p50',COLORS[2]),('p95_valid_ms','p95',COLORS[0]),('p99_valid_ms','p99',COLORS[1])):
            series(a[0,0],rows,'display_load',key,label,color)
        a[0,0].set(title='Latencia de respuestas válidas',ylabel='Milisegundos');a[0,0].legend(frameon=False)
        series(a[0,1],rows,'display_load','valid_per_minute','Respuestas válidas',COLORS[0])
        series(a[0,1],rows,'display_load','attempted_per_minute','Respuestas totales',COLORS[1])
        a[0,1].set(title='Rendimiento',ylabel='Respuestas/min');a[0,1].legend(frameon=False)
        series(a[1,0],rows,'display_load','error_pct','Error funcional',COLORS[4])
        a[1,0].set(title='Fallos y cuota',ylabel='Solicitudes fallidas (%)')
        for r in rows:r['limited_pct']=100*r.get('http_429',0)/max(1,r['requests'])
        series(a[1,0],rows,'display_load','limited_pct','HTTP 429',COLORS[1]);a[1,0].legend(frameon=False)
        enriched=[]
        for r in rows:
            item=dict(r)
            for service in set(['waf',services.get(folder.name,'gateway')]):
                item[service]=resource_cpu(folder,r,service)
            enriched.append(item)
        for i,service in enumerate(sorted(set(['waf',services.get(folder.name,'gateway')]))):
            series(a[1,1],enriched,'display_load',service,service+' (p95)',COLORS[i])
        series(a[1,1],enriched,'display_load','generator_host_busy_percent','Host generador (media)',COLORS[2])
        a[1,1].set(title='CPU observada',ylabel='% de las 2 vCPU del host');a[1,1].legend(frameon=False,fontsize=8)
        for ax in a.flat:knee(ax,display_record)
        export(fig,output/folder.name,f'{len(rows)} puntos reales · 120 s/punto · calentamiento y enfriamiento · mediana y rango de repeticiones\n'
               'Banda naranja: último 0 % a primer error. No equivale por sí sola a saturación. CPU de contenedor normalizada a 2 vCPU.')
        fields=['offered','offered_per_minute','repeat','measured_s','valid_per_minute','attempted_per_minute','valid_rps','p50_valid_ms','p95_valid_ms','p99_valid_ms','p50_ms','p95_ms','p99_ms','error_pct','http_429','dropped',
                'generator_host_busy_percent','generator_cpu_percent','accepted','limiting_signal']
        with (folder/'runs.csv').open('w') as stream:
            writer=csv.DictWriter(stream,fields,extrasaction='ignore');writer.writeheader();writer.writerows(rows)


def chat(root,output):
    folder=root/'chat'
    if not (folder/'runs.json').exists():return
    rows=read(folder/'runs.json');fig,a=canvas('Chat · 1 200 mensajes/min · mezcla con HLS','Lectores simultáneos en una sala')
    for r in rows:
        if not r.get('delivered'):
            for key in ('p50_ms','p95_ms','p99_ms'):r[key]=None
    for key,label,color in (('p50_ms','p50',COLORS[2]),('p95_ms','p95',COLORS[0]),('p99_ms','p99',COLORS[1])):
        series(a[0,0],rows,'readers',key,label,color)
    a[0,0].axhline(1000,color='#555',linestyle=':');a[0,0].set(title='Entrega a cada lector',ylabel='Milisegundos');a[0,0].legend(frameon=False)
    series(a[0,1],rows,'readers','delivered_per_minute','Entregas reales')
    xs=sorted({r['readers'] for r in rows});a[0,1].plot(xs,[1200*x for x in xs],':',color='#555',label='1 200 × lectores')
    a[0,1].set(title='Fan-out útil',ylabel='Entregas/min');a[0,1].legend(frameon=False)
    series(a[1,0],rows,'readers','delivery_error_pct','Oferta no completada',COLORS[4]);a[1,0].set(title='Rechazos y entregas respecto a lo ofrecido',ylabel='% de entregas esperadas')
    for r in rows:r['chat_cpu']=resource_cpu(folder,r,'chat')
    series(a[1,1],rows,'readers','chat_cpu','Chat p95')
    series(a[1,1],rows,'readers','generator_host_busy_percent','Host generador (media)',COLORS[2])
    a[1,1].set(title='CPU observada',ylabel='% de 2 vCPU');a[1,1].legend(frameon=False)
    if (folder/'knee.json').exists():
        for ax in a.flat:knee(ax,read(folder/'knee.json'))
    export(fig,output,'120 s/escalón · 25 emisores respetan 1 mensaje/cuenta/s · ACK y entrega a cada lector\n'
           'Incluye rechazos por estado de Streaming; no equivale a pérdida de mensajes confirmados. Sin entregas, el percentil se omite.')


def browser(root,output):
    folder=root/'browser'
    if not (folder/'runs.json').exists():return
    rows=read(folder/'runs.json');fig,a=canvas('Media · HLS 720p30 decodificado en Firefox','Reproductores simultáneos')
    for key,label,color in (('p50_ms','p50',COLORS[2]),('p95_ms','p95',COLORS[0]),('p99_ms','p99',COLORS[1])):
        series(a[0,0],rows,'players',key,label,color)
    a[0,0].axhline(5000,color='#555',linestyle=':');a[0,0].set(title='Primer fotograma',ylabel='Milisegundos');a[0,0].legend(frameon=False)
    series(a[0,1],rows,'players','started','Con primer fotograma');a[0,1].set(title='Reproducciones iniciadas',ylabel='Reproductores')
    series(a[1,0],rows,'players','mbps','Tráfico HLS recibido');a[1,0].set(title='Transferencia real',ylabel='Mbit/s')
    series(a[1,1],rows,'players','generator_host_busy_percent','Host generador (media)',COLORS[2])
    for r in rows:r['waf_cpu']=resource_cpu(folder,r,'waf')
    series(a[1,1],rows,'players','waf_cpu','WAF p95')
    a[1,1].set(title='CPU y límite del generador',ylabel='% de 2 vCPU');a[1,1].legend(frameon=False)
    export(fig,output,'Cinco fuentes RTMPS reales · TLS verificado · leases y heartbeats activos\n'
           'El generador también decodifica video; si se satura, el límite del servidor queda sin determinar.')


def hls(root,output):
    folder=root/'hls'
    if not (folder/'runs.json').exists():return
    rows=read(folder/'runs.json');isolated=all(r.get('load_profile')=='isolated-hls-corrected' for r in rows)
    fig,a=canvas('Media · HLS real · '+('curva aislada' if isolated else 'carga integrada con Chat'),'Clientes HLS simultáneos')
    for key,label,color in (('p50_ms','p50',COLORS[2]),('p95_ms','p95',COLORS[0]),('p99_ms','p99',COLORS[1])):
        series(a[0,0],rows,'viewers',key,label,color)
    a[0,0].set(title='Latencia HTTP de medios',ylabel='Milisegundos');a[0,0].legend(frameon=False)
    series(a[0,1],rows,'viewers','mbps','Medios transferidos');a[0,1].set(title='Rendimiento HLS',ylabel='Mbit/s')
    series(a[1,0],rows,'viewers','error_pct','Errores HTTP',COLORS[4]);a[1,0].set(title='Cambio desde 0 % de error',ylabel='Peticiones fallidas (%)')
    for r in rows:r['waf_cpu']=resource_cpu(folder,r,'waf')
    series(a[1,1],rows,'viewers','waf_cpu','WAF p95')
    series(a[1,1],rows,'viewers','generator_host_busy_percent','Generador, ventana activa',COLORS[2])
    a[1,1].set(title='CPU observada',ylabel='% de 2 vCPU');a[1,1].legend(frameon=False)
    if (folder/'knee.json').exists():
        for ax in a.flat:knee(ax,read(folder/'knee.json'))
    seconds=rows[0].get('seconds',120)
    export(fig,output,f'{seconds} s/escalón · segmentos completos nuevos + leases/heartbeats · cinco fuentes RTMPS reales\n'
           +('Sin Chat concurrente. ' if isolated else 'Chat crece simultáneamente. ')+'Transporte no equivale a fotogramas decodificados.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('test-results/p4-cloud'))
    p.add_argument('--out',type=Path,default=Path('assets/p4'))
    a=p.parse_args();a1(a.root,a.out/'a1');a2(a.root,a.out/'a2');curves(a.root,a.out)
    chat(a.root,a.out/'chat');browser(a.root,a.out/'media-hls')
    hls(a.root,a.out/'media-transporte')

// Real HLS manifests, initialization and complete live segments, paced by the
// playlist. This measures transport; first-segment time is not decoded first-frame time.
import http from 'k6/http';
import { sleep } from 'k6';
import { randomBytes } from 'k6/crypto';
import { Counter, Trend } from 'k6/metrics';
const fixture=JSON.parse(open(__ENV.P4_FIXTURE));
const base=__ENV.P4_ORIGIN;
const viewers=Number(__ENV.P4_LOAD);
const seconds=Number(__ENV.P4_SECONDS || 60);
const start=Number(__ENV.START_AT_MS || Date.now()+2000);
const requests=new Counter('hls_requests'),errors=new Counter('hls_errors'),segments=new Counter('hls_segments');
const received=new Counter('hls_bytes'),first=new Trend('hls_first_segment_ms',true),latency=new Trend('hls_latency_ms',true);
const stalls=new Counter('hls_stalls'),leases=new Counter('hls_leases'),leaseErrors=new Counter('hls_lease_errors');
const statusCounters={};
for(const status of [0,200,400,401,403,404,408,429,500,502,503,504,'other'])statusCounters[status]=new Counter('hls_status_'+status);
export const options={
  scenarios:{viewers:{executor:'per-vu-iterations',vus:viewers,iterations:1,maxDuration:(seconds+120)+'s'}},
  insecureSkipTLSVerify:false,summaryTrendStats:['avg','med','p(95)','p(99)','max'],
};
function uuid(){
  const a=new Uint8Array(randomBytes(16));a[6]=(a[6]&15)|64;a[8]=(a[8]&63)|128;
  const h=Array.from(a,v=>v.toString(16).padStart(2,'0')).join('');
  return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
}
function absolute(path,url){
  if(path.startsWith('https://'))return path;
  if(path.startsWith('/'))return base+path;
  return url.slice(0,url.lastIndexOf('/')+1)+path;
}
function media(url,binary=false){
  const r=http.get(url,{timeout:'5s',responseType:binary?'binary':'text',tags:{kind:'hls'}});
  requests.add(1);latency.add(r.timings.duration);errors.add(r.status===200?0:1);
  (statusCounters[r.status]||statusCounters.other).add(1);
  if(r.status===200)received.add(binary?r.body?.byteLength||0:(r.body||'').length);
  return r.status===200?r:null;
}
function leaseCall(path,method,body,token){
  const r=http.request(method,base+path,body?JSON.stringify(body):null,{timeout:'5s',headers:{
    'Content-Type':'application/json',...(token?{Authorization:'ViewerLease '+token}:{'Idempotency-Key':uuid()})},tags:{kind:'lease'}});
  leaseErrors.add([200,201,204].includes(r.status)?0:1);return r;
}
export default function(){
  if(Date.now()<start)sleep((start-Date.now())/1000);
  const sid=fixture.streams[(__VU-1)%fixture.streams.length].sessionId;
  let url=base+'/hls/'+sid+'/index.m3u8',initialized=new Set(),seen=new Set(),gotFirst=false,lease,lastBeat=0;
  const begin=Date.now(),end=begin+seconds*1000;
  let lastSegment=begin;
  try{
    while(Date.now()<end){
      const r=media(url);
      if(!r){sleep(.5);continue;}
      const text=r.body||'';
      if(!text.startsWith('#EXTM3U')){errors.add(1);sleep(.5);continue;}
      const lines=text.split(/\r?\n/).filter(v=>v&&!v.startsWith('#'));
      if(text.includes('#EXT-X-STREAM-INF')){
        if(lines.length)url=absolute(lines[0],url);
        continue;
      }
      const init=/#EXT-X-MAP:URI="([^"]+)"/.exec(text);
      if(init&&!initialized.has(init[1])){
        if(media(absolute(init[1],url),true))initialized.add(init[1]);
      }
      // First request starts at the live edge. Later requests fetch every newly
      // published complete segment, never a fixed object repeatedly.
      const initial=seen.size===0;
      const wanted=initial?lines.slice(-1):lines;
      if(initial)for(const path of lines.slice(0,-1))seen.add(path);
      for(const path of wanted){
        if(seen.has(path))continue;
        if(media(absolute(path,url),true)){
          seen.add(path);segments.add(1);lastSegment=Date.now();
          if(!gotFirst){
            gotFirst=true;first.add(Date.now()-begin);
            const response=leaseCall('/api/streams/sessions/'+sid+'/viewer-leases','POST',null);
            if(response.status===201||response.status===200){try{lease=response.json();leases.add(1);}catch(_){leaseErrors.add(1);}}
            lastBeat=Date.now();
          }
        }
      }
      if(lease&&Date.now()-lastBeat>=10000){
        leaseCall('/api/streams/viewer-leases/'+lease.leaseId+'/heartbeat','PUT',null,lease.leaseToken);lastBeat=Date.now();
      }
      if(Date.now()-lastSegment>5000){stalls.add(1);lastSegment=Date.now();}
      sleep(.5);
    }
  }finally{
    if(lease)leaseCall('/api/streams/viewer-leases/'+lease.leaseId,'DELETE',null,lease.leaseToken);
  }
}
export function handleSummary(data){
  const count=k=>data.metrics[k]?.values?.count||0;
  const times=data.metrics.hls_latency_ms?.values||{};
  return {'k6.json':JSON.stringify({viewers,seconds,statuses:Object.fromEntries(Object.keys(statusCounters).map(s=>[s,count('hls_status_'+s)])),requests:count('hls_requests'),errors:count('hls_errors'),
    segments:count('hls_segments'),bytes:count('hls_bytes'),stalls:count('hls_stalls'),leases:count('hls_leases'),lease_errors:count('hls_lease_errors'),
    first_segment:data.metrics.hls_first_segment_ms?.values||{},p50_ms:times.med,p95_ms:times['p(95)'],p99_ms:times['p(99)'],
    elapsed_ms:data.state.testRunDurationMs},null,2)};
}

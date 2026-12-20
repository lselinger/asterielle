// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {paintStorage} from '/observatory-storage.js';
import {instrumentIcon} from '/instrument.js';
import {opportunityGauge} from '/pulse-opportunity.js';

const STORE='asterielle.pulse.controls.v1', LIMIT=160, WINDOW=120;
const phases={ready:'Ready',disconnected:'Disconnected',imaging:'Imaging',preparing:'Preparing',acquiring:'Acquiring',
  stopping:'Stopping',stopped:'Complete',failed:'Needs attention',connecting:'Connecting',disconnecting:'Disconnecting',
  focusing:'Focusing',tracking:'Tracking',acquired:'Acquired',action_required:'Action required',aligning:'Aligning'};
const sources={alpaca:'Onboard Alpaca',recorded:'Recorded Sky',simulator:'Simulator',indoor:'Indoor Hybrid',telescope:'Native telescope'};
const severity=new Set(['all','info','warning','error']);
const subsystems=['Application','Acquisition','Stacking','Preview','Storage','Communications','Recovery'];
const fmt=new Intl.NumberFormat(undefined,{maximumFractionDigits:2});
const number=v=>fmt.format(v), count=v=>String(v), suffix=unit=>v=>number(v)+' '+unit;
const pct=suffix('%'), ms=suffix('ms'), bytes=value=>{
  let v=value;
  for(const unit of ['B','KiB','MiB','GiB','TiB']){
    if(v<1024||unit==='TiB')return fmt.format(v)+' '+unit;
    v/=1024;
  }
};
const bps=v=>bytes(v)+'/s';
const span=seconds=>{
  const s=Math.floor(seconds),m=Math.floor(s/60),h=Math.floor(m/60),d=Math.floor(h/24);
  return d?d+'d '+h%24+'h':h?h+'h '+m%60+'m':m?m+'m '+s%60+'s':s+'s';
};
const timeLabel=stamp=>new Date(stamp*1000).toLocaleTimeString(undefined,{hour12:false});
const defs={
  host:[
    ['cpu_percent','Host CPU · all cores',pct],['used_bytes','RAM used',bytes],['available_bytes','RAM available',bytes,1],
    ['memory_bytes','RAM total',bytes,2],['load','Load · 1/5/15 min',v=>v.map(number).join(' / '),1],
    ['temperature_c','CPU temperature',suffix('°C'),1],['temperature_source','CPU sensor',String,2],['core_throttle_events','Core throttle events · cumulative',count,2],
    ['swap_used_bytes','Swap used',bytes,1],['swap_bytes','Swap total',bytes,2],
    ['swap_in_bps','Swap in',bps,2],['swap_out_bps','Swap out',bps,2],['uptime_seconds','Host uptime',span,2],
  ],
  app:[
    ['cpu_percent','Process CPU · 100% per core',pct],['rss_bytes','Process RSS',bytes],['uptime_seconds','Application uptime',span,1],
    ['http_connections','HTTP requests in flight',count,2],['valid_sign_ins','Valid browser sign-ins',count,2],
    ['viewers','Pulse viewers',count,1],['scheduler_delay_ms','Sampler delay',ms,2],['browser_ms','Telemetry request',ms,1],
    ['decoder_cpu','FFmpeg CPU',pct,1],['decoder_rss','FFmpeg RSS',bytes,1],
    ['other_cpu','Other child CPU',pct,2],['other_rss','Other child RSS',bytes,2],
  ],
  io:[
    ['disk_read_bps','Disk read',bps],['disk_write_bps','Disk write',bps],['disk_busy_percent','Busiest disk',pct],
    ['filesystem_total','Profile volume total',bytes],['filesystem_free','Profile volume available',bytes],
    ['rx_bps','Network receive',bps],['tx_bps','Network transmit',bps],
  ],
  photon:[
    ['integration_seconds','Accepted integration',span],['requested_seconds','Requested exposure',suffix('s'),1],['accepted','Accepted',count],['rejected','Rejected',count],
    ['trail_rejected','Independent trail exclusions',count,1],
    ['cloud_rejected','Independent possible-cloud exclusions',count,1],
    ['rejected_pixel_samples','Pixel samples excluded',count,1],
    ['rejection_fraction','Pixel exclusion rate',v=>(100*v).toFixed(3)+'%',2],
    ['integration_processing_seconds','Final integration compute',suffix('s'),1],
    ['final_integration','Integration product',v=>({
      'running-mean':'Running mean','processing':'Refining','complete':'Refined',
      'insufficient-exposures':'Mean · small stack','outside-memory-budget':'Mean · frame too large',
      'cancelled':'Mean · stopped','unavailable':'Mean · refinement unavailable'
    })[v],2],
    ['processed','Processed',count,1],['delivered','Delivered',count,2],['discovered','Found',count,2],
    ['queue','Queue / capacity',String,1],['queue_peak','Queue peak',count,2],['backpressure_seconds','Total backpressure',suffix('s'),1],
    ['processing_ms','Frame processing',ms,1],['processing_mean_ms','Mean processing',ms,1],
    ['queue_wait_ms','Frame queue wait',ms,1],['render_queue_ms','Render worker wait',ms,1],['render_ms','Preview rendering',ms,1],
    ['publish_wait_ms','Rendered → published',ms,1],['preview_total_ms','Scheduled → published',ms,2],
    ['preview_revision','Preview revision',count,1],['previews_coalesced','Display updates coalesced',count,2],
    ['arrival_interval_ms','Measured arrival interval',v=>suffix('s')(v/1000),1],
    ['cadence_seconds','Original exposure cadence',suffix('s'),1],['exposure','Exposure',suffix('s'),1],
    ['mount_mode','Observing mount mode',String,1],['worker_active','Acquisition worker',v=>v?'Active':'Idle',1],
    ['transfer_bytes_done','Native bytes verified',bytes,1],['transfer_bytes_total','Native bytes planned',bytes,1],
    ['transfer_bytes_written','Native bytes written',bytes,1],['transfer_files','Native files verified',count,1],
    ['transfer_file_count','Native files planned',count,2],['registration_rms_px','Registration RMS',suffix('px'),1],['matched_stars','Matched stars',count,1],
  ],
  observatory:[
    ['model','Model',String],['source','Link source',String],
    ['arm','Arm',String],['mount','Mount',String],['mount_mode','Mount mode',String,1],
    ['tracking','Tracking',v=>v?'On':'Off'],['altitude','Altitude',suffix('°'),1],['azimuth','Azimuth',suffix('°'),1],
    ['camera','Camera',String,1],['filter','Filter',String,1],['owned_interfaces','Owned interfaces',count,1],
    ['observed_reconnections','Observed recoveries',count,1],
  ],
};
const plots={
  host:[['Host CPU',[['cpu_percent','All cores']],100]],
  app:[['Process CPU',[['app.cpu_percent','100% per core']],null]],
  io:[['Network',[['rx_bps','Receive'],['tx_bps','Transmit']],null],
      ['Disk',[['disk_read_bps','Read'],['disk_write_bps','Write']],null]],
  photon:[['Frame latency',[['photon.processing_ms','Processing'],['photon.render_ms','Render']],null],
    ['Preview publication',[['photon.publish_wait_ms','Render to publication']],null]],
};
const NS='http://www.w3.org/2000/svg';
const el=(tag,cls,value)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=value;return e;};
const svgEl=(tag,attrs)=>{const e=document.createElementNS(NS,tag);for(const [key,value] of Object.entries(attrs))e.setAttribute(key,value);return e;};
function button(label,action){const b=el('button','pulse-button',label);b.type='button';b.onclick=action;return b;}
function text(node,value){if(node.textContent!==value)node.textContent=value;}
function select(label,values){const field=el('label','',label), input=el('select');for(const value of values){
  const option=el('option','',value==='all'?'All':value[0].toUpperCase()+value.slice(1));option.value=value;input.append(option);}
  field.append(input);return {field,input};
}
function readPrefs(){
  try{const saved=JSON.parse(localStorage.getItem(STORE));return {
    level:severity.has(saved?.level)?saved.level:'all',
    subsystem:subsystems.includes(saved?.subsystem)?saved.subsystem:'all',
    console:saved?.console===true,
  };}catch{return {level:'all',subsystem:'all',console:false};}
}
function graph(title, series, max){
  const paths=series.map(([key])=>key);
  const base=el('figure','pulse-chart'),cap=el('figcaption','',title), peak=el('span');
  const key=el('div','pulse-chart-key');
  for(const [,label] of series)key.append(el('span','',label));
  cap.append(peak);
  const svg=svgEl('svg',{viewBox:'0 0 260 58',preserveAspectRatio:'none',role:'img','aria-label':title+' over the last '+WINDOW+' seconds'});
  const traces=paths.map(()=>svgEl('path',{}));svg.append(...traces);base.append(cap,svg,key);base.hidden=true;
  const format=paths[0].endsWith('_bps')?bps:paths[0].endsWith('_ms')?ms:pct;
  return {base, update(rows,now){
    const points=paths.map(key=>rows.map(r=>[r.at,key.split('.').reduce((o,k)=>o?.[k],r)]));
    const measured=points.flat().filter(([at,v])=>at>=now-WINDOW&&Number.isFinite(v));
    base.hidden=!measured.length;
    if(!measured.length)return;
    const upper=max??Math.max(1,...measured.map(([,v])=>v));
    text(peak,'0 – '+format(upper)+' · '+WINDOW+' s');
    points.forEach((series,i)=>{
      let prior=0,path='';
      for(const [at,v] of series){
        if(!Number.isFinite(v)||at<now-WINDOW){prior=0;continue;}
        const x=Math.min(260,Math.max(0,(1-(now-at)/WINDOW)*260)),y=56-Math.min(1,v/upper)*53;
        path+=(prior&&at-prior<4?'L':'M')+x.toFixed(1)+' '+y.toFixed(1);
        prior=at;
      }
      traces[i].setAttribute('d',path);
    });
  }};
}
function section(key,title){
  const root=el('section','pulse-group pulse-'+key),head=el('h3','',title);
  const context=el('div','pulse-context'),status=el('strong'),info=el('span','pulse-source'),list=el('dl');
  context.append(status,info);
  root.append(head,context,list);
  const fields=defs[key].map(([name,label,format,wide])=>{
    const row=el('div',wide===2?'pulse-wide pulse-extended':wide?'pulse-wide':''),value=el('dd');row.hidden=true;
    row.append(el('dt','',label),value);list.append(row);
    return {name,format,row,value};
  });
  const graphs=(plots[key]||[]).map(args=>graph(...args));
  if(graphs.length){
    const charts=el('div','pulse-charts');charts.append(...graphs.map(g=>g.base));root.append(charts);
  }
  const extra=el('div','pulse-wide pulse-extra');root.append(extra);
  return {root, status, info, extra, update(values,history,now){
    for(const {name,format,row,value} of fields){
      const data=values[name];
      row.hidden=data===undefined||data===null;
      if(name==='temperature_c'){
        const limit=values.temperature_critical_c;
        row.dataset.hot=String(Number.isFinite(data)&&data>=Math.min(90,Number.isFinite(limit)?limit-10:90));
        value.title=Number.isFinite(limit)?'Kernel critical temperature '+limit+' °C':'';
      }
      if(!row.hidden)text(value,format(data));
    }
    graphs.forEach(g=>g.update(history,now));
  }};
}
function detailed(target,rows){
  const signature=JSON.stringify(rows);
  if(target.dataset.signature===signature)return;
  target.dataset.signature=signature;
  target.replaceChildren(...rows.map(row=>el('p','pulse-detail-line',row)));
}
function coreBars(target,cores){
  if(!target.firstChild||target.childElementCount!==cores.length||
     cores.some(([id],i)=>target.children[i]?.dataset.core!==id)){
    target.replaceChildren(...cores.map(([id])=>{
      const row=el('label','','#'+id),meter=el('meter');row.dataset.core=id;
      meter.max=100;meter.setAttribute('aria-label','CPU core '+id);row.append(meter);return row;
    }));
  }
  cores.forEach(([id,value],i)=>{
    const meter=target.children[i].lastChild;meter.value=value;meter.title='Core '+id+' · '+pct(value);
  });
}
function eventRow(event){
  const row=el('li');row.dataset.level=event.severity;row.dataset.sequence=event.sequence;
  const stamp=el('time','pulse-event-time',timeLabel(event.at));stamp.dateTime=new Date(event.at*1000).toISOString();
  row.append(stamp,el('span','pulse-event-subsystem',event.subsystem),el('span','pulse-event-message',event.message));
  if(event.source)row.append(el('span','pulse-event-time',' · '+event.source));
  if(event.details){
    const extra=el('details');
    const terms={processing_ms:'Frame time',rms_px:'Registration RMS',matches:'Matched stars',bytes:'Written',accepted:'Accepted',rejected:'Rejected',
      trail_check_ms:'Trail check (ms)',transparency_vs_recent:'Relative stellar flux',background_rise_adu:'Brighter sky (ADU)',
      frame:'Frame',speed:'Replay speed',integration_seconds:'Accepted integration',failures:'Failures',timeouts:'Timeouts'};
    extra.append(el('summary','','Details'),el('div','',Object.entries(event.details).map(([key,value])=>
      (terms[key]||key)+': '+(key==='bytes'?bytes(value):key.endsWith('_ms')?ms(value):key.endsWith('_seconds')?span(value):number(value))).join(' · ')));
    row.append(extra);
  }
  return row;
}

export function mountPulse(root,{detached=false,fromObserve=false}={}){
  const prefs=readPrefs();
  const viewer=Array.from(crypto.getRandomValues(new Uint8Array(16)),i=>i.toString(16).padStart(2,'0')).join('');
  let closed=false, visible=true, running=false, timer=null, request=null, failures=0, after=0, since=0;
  let history=[],events=[],paused=false,follow=true,last=null;
  const head=el('header','pulse-head'),title=el('h2','pulse-heading','Pulse'),health=el('span','pulse-live','Waiting for a sample');
  health.setAttribute('role','status');title.prepend(instrumentIcon('pulse',{tile:true}));head.append(title,health);
  let onHashChange;
  if(detached){
    const back=el('a','pulse-button');
    function returnRoute(){
      const observe=location.hash==='#observe';
      back.href=observe?'/observe':'/?tool=pulse';
      return observe;
    }
    onHashChange=()=>{back.textContent=returnRoute()?'Return to Observe':'Return to Workbench';};
    window.addEventListener('hashchange',onHashChange);
    onHashChange();
    back.onclick=event=>{
      if(!window.opener||window.opener.closed)return;
      try{
        const opener=window.opener;
        if(returnRoute()){
          if(opener.location.pathname!=='/observe')return;
        }else if(!opener.document.querySelector('[data-tool=pulse]')){
          opener.location.assign(back.href);
        }
        opener.focus();event.preventDefault();window.close();
      }catch{/* Keep the link available when the opener changes origin. */}
    };
    head.append(back);
  }else{
    const launch=el('a','pulse-button','Detach');launch.href=fromObserve?'/pulse#observe':'/pulse';
    launch.target='asterielle-pulse';
    launch.onclick=event=>{
      const view=window.open(launch.href,launch.target,'popup,width=1240,height=930');
      if(view){event.preventDefault();view.focus();}
    };
    head.append(launch);
  }
  const regions=Object.fromEntries([['photon','Photon engine'],['observatory','Observatory'],['host','Linux host'],
    ['app','Asterielle process'],['io','Host I/O']].map(([key,label])=>[key,section(key,label)]));
  const main=el('div','pulse-main');
  const opportunity=opportunityGauge();
  main.append(opportunity.element);
  const cores=el('div','pulse-cores');cores.setAttribute('aria-label','Per-core CPU utilization');regions.host.extra.append(cores);
  const wire=el('section','pulse-group pulse-wide pulse-wire'),wireBody=el('div');wire.append(el('h3','','Device communications'),wireBody);
  const system=el('div','pulse-system');
  system.append(regions.host.root,regions.app.root);
  const storage=el('div','pulse-storage');storage.setAttribute('aria-label','Storage capacity');
  regions.observatory.root.append(storage);
  main.append(regions.photon.root,regions.observatory.root,system,regions.io.root,wire);
  const console=el('section','pulse-console pulse-wide'),consoleBody=el('div','pulse-console-body');
  const titleRow=el('div','pulse-context'),heading=el('h3','','Observatory events'),show=button('Show events',()=>{
    prefs.console=!prefs.console;console.dataset.visible=String(prefs.console);setDisclosure();save();paintEvents();
  });
  function setDisclosure(){
    show.setAttribute('aria-expanded',String(prefs.console));
    text(show,prefs.console?'Hide events':'Show events');
  }
  setDisclosure();titleRow.append(heading,show);
  console.dataset.visible=String(prefs.console);
  const controls=el('div','pulse-controls'), list=el('ol','pulse-events'), note=el('span','pulse-event-time');
  list.tabIndex=0;list.setAttribute('aria-label','Recent observatory events');
  const level=select('Severity',['all',...Array.from(severity).slice(1)]), subsystem=select('Subsystem',['all',...subsystems]);
  level.input.value=prefs.level;subsystem.input.value=prefs.subsystem;
  const search=el('input');search.type='search';search.maxLength=80;search.placeholder='Filter recent events';
  const searchLabel=el('label','','Search');searchLabel.append(search);
  const pause=button('Pause',()=>{paused=!paused;pause.setAttribute('aria-pressed',String(paused));text(pause,paused?'Resume':'Pause');if(!paused)paintEvents();});
  pause.setAttribute('aria-pressed','false');
  const latest=button('Follow latest',()=>{follow=true;paused=false;pause.setAttribute('aria-pressed','false');text(pause,'Pause');paintEvents();});
  const copy=button('Copy',async()=>{
    try { await navigator.clipboard.writeText(JSON.stringify(selection(),null,2));text(note,'Copied selected events.'); }
    catch { text(note,'Clipboard is unavailable. Use Export.'); }
  });
  const exportButton=button('Export',()=>{
    const link=el('a');const local=URL.createObjectURL(new Blob([JSON.stringify(selection(),null,2)],{type:'application/json'}));
    link.href=local;link.download='asterielle-pulse-events.json';link.click();setTimeout(()=>URL.revokeObjectURL(local),5000);
  });
  controls.append(level.field,subsystem.field,searchLabel,pause,latest,copy,exportButton);
  consoleBody.append(controls,list,note);console.append(titleRow,consoleBody);
  const foot=el('footer','pulse-footer');
  root.replaceChildren(head,main,console,foot);
  function save(){try{localStorage.setItem(STORE,JSON.stringify(prefs));}catch{}}
  function selection(){
    const term=search.value.trim().toLowerCase();
    return events.filter(e=>(prefs.level==='all'||e.severity===prefs.level)&&
      (prefs.subsystem==='all'||e.subsystem===prefs.subsystem)&&
      (!term||[e.message,e.subsystem,e.source].join(' ').toLowerCase().includes(term)));
  }
  level.input.onchange=()=>{prefs.level=level.input.value;save();paintEvents(true);};
  subsystem.input.onchange=()=>{prefs.subsystem=subsystem.input.value;save();paintEvents(true);};
  search.oninput=()=>paintEvents(true);
  list.addEventListener('scroll',()=>{if(!paused)follow=list.scrollHeight-list.scrollTop-list.clientHeight<26;});
  function paintEvents(force=false){
    if((paused&&!force)||root.dataset.scale==='compact')return;
    const rows=selection(),bottom=follow;
    const scroll=list.scrollTop,existing=new Map(Array.from(list.children,e=>[Number(e.dataset.sequence),e]));
    const allowed=new Set(rows.map(e=>e.sequence));
    for(const entry of list.children.length?Array.from(list.children):[]){
      if(!allowed.has(Number(entry.dataset.sequence)))entry.remove();
    }
    let previous=null;
    for(const entry of rows){
      const node=existing.get(entry.sequence)||eventRow(entry);
      const next=previous?previous.nextElementSibling:list.firstElementChild;
      if(node!==next)list.insertBefore(node,next);
      previous=node;
    }
    list.scrollTop=bottom?list.scrollHeight:scroll;
    text(note,rows.length?rows.length+' matching events':'No events match this filter.');
    copy.disabled=exportButton.disabled=!rows.length;
  }
  function paint(data,browser){
    if(!data.sample?.at)return;
    const sample=data.sample,h=sample.host,a=sample.app,s=sample.photon,o=sample.observatory;
    const stale=Date.now()/1000-sample.at>6;
    root.dataset.stale=String(stale);
    text(health,stale?'Waiting for a fresh sample':'Live · '+timeLabel(sample.at));
    text(foot,[data.version_label||data.milestone,data.architecture,'Python '+data.python].join(' · '));
    const values={
      host:h,app:{...a,viewers:data.viewers,browser_ms:browser,
        decoder_cpu:a.children?.decoder?.cpu_percent,decoder_rss:a.children?.decoder?.rss_bytes,
        other_cpu:a.children?.other?.cpu_percent,other_rss:a.children?.other?.rss_bytes},
      photon:{...s,queue:Number.isFinite(s.queue_depth)&&Number.isFinite(s.queue_limit)?s.queue_depth+' / '+s.queue_limit:null,
        exposure:s.source==='alpaca'?s.exposure_seconds:(s.exposure_seconds??s.seconds),requested_seconds:s.source==='alpaca'?s.seconds:null,processing_mean_ms:Number.isFinite(s.processing_mean_seconds)?s.processing_mean_seconds*1000:null},
      observatory:o,io:{...h,filesystem_total:h.filesystem?.total_bytes,filesystem_free:h.filesystem?.available_bytes},
    };
    for(const [key,region] of Object.entries(regions))region.update(values[key],history,sample.at);
    const phase=s.outcome?{completed:'Completed',failed:'Failed',stopped:'Stopped'}[s.outcome]:phases[s.phase]||s.phase;
    text(regions.photon.status,phase||(last?'State unavailable':'Idle'));
    const mode=s.source==='recorded'&&s.speed?s.speed+'× replay':'';
    text(regions.photon.info,[sources[s.source],s.target,mode].filter(Boolean).join(' · '));
    text(regions.observatory.status,o.connection||'State unavailable');
    paintStorage(storage,stale?null:o.storage,undefined,{compact:true});
    regions.observatory.root.dataset.summary=String(o.connection==='Disconnected'||!Object.keys(o).some(key=>key!=='connection'));
    coreBars(cores,h.cores||[]);
    detailed(regions.io.extra,(h.interfaces||[]).map(row=>[row.name,row.state,
      Number.isFinite(row.rx_bps)&&'Rx '+bps(row.rx_bps),Number.isFinite(row.tx_bps)&&'Tx '+bps(row.tx_bps)].filter(Boolean).join(' · ')));
    const wireRows=Object.entries(sample.communications).map(([name,v])=>[name,number(v.exchanges)+' exchanges',
      number(v.completed)+' replies',number(v.failures)+' failed',number(v.timeouts)+' timed out',
      Number.isFinite(v.rtt_last_ms)&&'last RTT '+ms(v.rtt_last_ms),
      Number.isFinite(v.rtt_mean_ms)&&'mean RTT '+ms(v.rtt_mean_ms),
      Number.isFinite(v.last_success)&&'last reply '+timeLabel(v.last_success)].filter(Boolean).join(' · '));
    wire.hidden=!wireRows.length;detailed(wireBody,wireRows);
    paintEvents();
  }
  function schedule(delay=1250){if(!closed&&visible&&!document.hidden&&!running){clearTimeout(timer);timer=setTimeout(poll,delay);}}
  async function poll(){
    if(closed||!visible||document.hidden||running)return;
    running=true;
    opportunity.refresh();
    const started=performance.now(),controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),4800);request=controller;
    try{
      const response=await fetch('/api/pulse/v1?'+new URLSearchParams({viewer,after,since}),{cache:'no-store',signal:controller.signal});
      if(response.status===401){root.dataset.stale='true';text(health,'Sign in to reconnect');return;}
      if(!response.ok)throw Error('Pulse HTTP request failed');
      const data=await response.json();
      if(data.last_event<after||data.last_sample<since){history=[];events=[];}
      history=history.concat(data.history).slice(-WINDOW);events=events.concat(data.events).slice(-LIMIT);
      after=data.last_event;since=data.last_sample;failures=0;
      paint(data,performance.now()-started);last=data;
    }catch{
      if(!closed&&visible&&!document.hidden){
        failures++;
        root.dataset.stale='true';text(health,last?.sample?.at?'Reconnecting · last '+timeLabel(last.sample.at):'Connecting to telemetry');
      }
    }finally{
      running=false;request=null;clearTimeout(timeout);schedule(Math.min(5000,1250+failures*500));
    }
  }
  function size(){
    const width=root.clientWidth;
    const cardHeight=detached?window.innerHeight:root.closest('[data-tool=pulse]')?.clientHeight??root.clientHeight;
    const scale=width<510||cardHeight<380?'compact':width<950||cardHeight<650?'medium':'expanded';
    if(root.dataset.scale!==scale){root.dataset.scale=scale;paintEvents();}
  }
  const sizing=new ResizeObserver(size);
  const intersection=new IntersectionObserver(entries=>{
    visible=entries[0].isIntersecting;
    if(visible)schedule(0);else{clearTimeout(timer);request?.abort();}
  });
  function visibility(){
    if(document.hidden){clearTimeout(timer);request?.abort();}
    else schedule(0);
  }
  sizing.observe(root.closest('[data-tool=pulse]')||root);intersection.observe(root);window.addEventListener('resize',size);document.addEventListener('visibilitychange',visibility);
  window.addEventListener('pageshow',visibility);
  schedule(0);
  return {relayout(){sizing.disconnect();sizing.observe(root.closest('[data-tool=pulse]')||root);size();},
    close(){closed=true;opportunity.close();clearTimeout(timer);request?.abort();sizing.disconnect();intersection.disconnect();
    if(onHashChange)window.removeEventListener('hashchange',onHashChange);
    document.removeEventListener('visibilitychange',visibility);window.removeEventListener('pageshow',visibility);window.removeEventListener('resize',size);}};
}

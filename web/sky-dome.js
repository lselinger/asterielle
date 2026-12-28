// SPDX-License-Identifier: GPL-3.0-or-later
// Read-only projection of authoritative angular geometry and planner samples.
import {siteClock} from '/observing-time.js';
const TAU = Math.PI * 2;
const RAD = Math.PI / 180;
const DEG = 1 / RAD;
const mod = x => (x % 360 + 360) % 360;
const finite = Number.isFinite;
const colors = {clear:'#389e89',obstructed:'#ad594d',unknown:'#242c48',uncertain:'#a18352'};
const names = {clear:'Clear',obstructed:'Obstructed',unknown:'Unknown',uncertain:'Uncertain edge or conflict'};
const node = (tag, text) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
};

export function axisView(az, el, bearing, tilt) {
  const a = (az-bearing)*RAD, h = el*RAD, t = tilt*RAD;
  const north = Math.cos(a)*Math.cos(h), up = Math.sin(h);
  return [Math.sin(a)*Math.cos(h), -(north*Math.cos(t)+up*Math.sin(t)), up*Math.cos(t)-north*Math.sin(t)];
}

export function skyDirection(x,y,bearing,tilt) {
  const depth2 = 1-x*x-y*y;
  if (depth2 < 0) return null;
  const depth = Math.sqrt(depth2), t = tilt*RAD;
  const north = -y*Math.cos(t)-depth*Math.sin(t), up = -y*Math.sin(t)+depth*Math.cos(t);
  if (up < 0) return null;
  return [mod(bearing+Math.atan2(x,north)*DEG), Math.asin(Math.min(1,up))*DEG];
}

function clipped(points) {
  const result = [];
  for (let i=0; i<points.length; i++) {
    const a = points[i], b = points[(i+1)%points.length];
    if (a[2] >= 0) result.push(a);
    if ((a[2] < 0) !== (b[2] < 0)) {
      const u = a[2]/(a[2]-b[2]);
      result.push([a[0]+(b[0]-a[0])*u,a[1]+(b[1]-a[1])*u,0]);
    }
  }
  return result;
}

function byTime(list, instant) {
  return list?.find(r => Date.parse(r.start.utc) <= instant && instant < Date.parse(r.end.utc));
}

const clearanceLabels={
  survey_clear:'Inside a measured clear band', survey_obstructed:'Inside a measured obstruction',
  unmeasured_region:'No measured band here', measurement_boundary:'Measurement uncertainty at a band edge',
  conflicting_or_boundary:'Measurements conflict or overlap an uncertain edge',
  stale_measurement:'Survey expired', before_measurement:'Before the survey measurement',
  site_changed:'Survey belongs to another site position', instrument_changed:'Survey belongs to another placement',
  invalidated:'Survey invalidated', bearing_undefined:'Bearing is undefined near zenith',
  geometric_horizon:'Below the geometric horizon',planner_limits:'Outside the selected altitude or direction limits',
};

export function siteTime(ms, site, seconds=false) {
  return siteClock(site.timezone, {month:'short',day:'numeric',
    hour:'2-digit',minute:'2-digit',...(seconds?{second:'2-digit'}:{}),
    hourCycle:'h23',timeZoneName:'shortOffset'}).format(ms);
}

// Split only at supplied planning boundaries. This is presentation, not a new visibility calculation.
export function observingIntervals(track, darkness, start, end) {
  if (!track || !finite(start) || !finite(end) || end<=start) return [];
  const obstruction=track.obstruction?.intervals||[], geometry=track.intervals||[];
  const opportunities=track.opportunity?.intervals||[], dark=darkness||[];
  const cuts=[...new Set([start,end,...[obstruction,geometry,opportunities,dark].flatMap(rows=>
    rows.flatMap(row=>[Date.parse(row.start.utc),Date.parse(row.end.utc)]))
    .filter(at=>at>start&&at<end)])].sort((a,b)=>a-b);
  const intervals=[];
  for (let i=1;i<cuts.length;i++){
    const a=cuts[i-1], b=cuts[i], instant=(a+b)/2;
    const band=byTime(obstruction,instant), eligible=byTime(opportunities,instant);
    const clear=band?.state, reason=band?.reason;
    const evidence=clearanceLabels[reason] || (reason?reason.replaceAll('_',' '):
      clear==='clear'?'Above the selected skyline':clear==='obstructed'?'Below the entered skyline':'Clearance is unknown');
    const details=[evidence];
    const inGeometry=byTime(geometry,instant);
    if(!inGeometry&&!['geometric_horizon','planner_limits'].includes(reason))details.push('Outside the altitude or direction limits');
    if(!byTime(dark,instant))details.push(darkness?'Outside astronomical darkness':'Darkness unavailable');
    let state='outside';
    if(clear==='obstructed')state='obstructed';
    else if(inGeometry&&(clear!=='clear'||track.opportunity?.clearance==='unknown'))state='unknown';
    else if(eligible&&clear==='clear')state='usable';
    const text=details.join(' · ');
    const last=intervals.at(-1);
    if(last?.state===state&&last.reason===text)last.end=b;
    else intervals.push({start:a,end:b,state,reason:text});
  }
  return intervals;
}

export const intervalLabels={usable:'Usable',obstructed:'Obstructed',unknown:'Unknown clearance',outside:'Outside observing limits'};

export function renderIntervals(list, intervals, site, select) {
  const signature=JSON.stringify([site?.timezone,intervals]);
  if(list.dataset.intervals===signature)return;
  list.dataset.intervals=signature;
  list.replaceChildren(...intervals.map(row=>{
    const item=node('li');
    item.dataset.state=row.state;
    item.append(node('strong',intervalLabels[row.state]),node('span',' · '+row.reason));
    const times=node('div');
    for(const [edge,at] of [['Start',row.start],['End',row.end]]){
      const button=node('button',edge+' '+siteTime(at,site,true));
      button.type='button';button.dataset.instant=String(at);button.onclick=()=>select(at);
      times.append(button);
    }
    item.append(times);
    return item;
  }));
}

export function createSkyDome({context, refresh, checkAuthority, verifySite=()=>Promise.resolve(), rejectEvidence, openFrame}) {
  const find = id => document.getElementById(id);
  const dialog = find('sky-dome-dialog');
  const canvas = find('sky-dome-canvas'), ctx = canvas.getContext('2d');
  const time = find('sky-dome-time'), stats = find('sky-dome-stats'), state = find('sky-dome-status');
  const minimum = find('sky-dome-minimum'), target = find('sky-dome-target'), readout = find('sky-dome-readout');
  const direction = find('sky-dome-direction'), startTime = find('sky-dome-time-label');
  const viewport = find('sky-dome-view');
  let bearing = 0, tilt = 28, drag, pending, wanted = '', data = null, frameState = null;
  let size = {w:0,h:0,scale:1}, selection = null, requested, timer, drawId;
  let currentPointing = null, targetList = '', watcher, handoff=null, chosenTime=null;
  const baseContext=context;
  context=()=>{
    const base=baseContext();
    if(!handoff)return base;
    const current=handoff.read();
    if(!current)return {...base,window:null,tracks:[],invalidHandoff:true};
    return {...base,...current};
  };
  const intervalsFor=(info,row)=>observingIntervals(row?.data,info.darkness,
    Date.parse(info.window?.start?.utc),Date.parse(info.window?.end?.utc));

  function timeValue() {
    const {window} = context();
    const start = Date.parse(window?.start?.utc), end = Date.parse(window?.end?.utc);
    if (!(finite(start) && finite(end) && end>start)) {
      return handoff?NaN:context().site?.simulation_site?Date.parse(context().site.simulated_at):Date.now();
    }
    return finite(chosenTime)&&chosenTime>=start&&chosenTime<=end?chosenTime:start;
  }
  function updateTimeLabel(now) {
    const info=context(), from=Date.parse(info.window?.start?.utc), until=Date.parse(info.window?.end?.utc);
    const available=finite(from)&&finite(until)&&until>from;
    time.disabled=!available;
    if(available){time.max=String(until-from);time.value=String(now-from);}
    const valid=finite(now)&&info.site;
    startTime.textContent=valid?siteTime(now,info.site,true):'Time unavailable';
    time.setAttribute('aria-valuetext',startTime.textContent);
    const clock=info.site?.simulation_site?Date.parse(info.site.simulated_at):Date.now();
    const nowButton=find('sky-dome-now');
    nowButton.disabled=!available||!finite(clock)||clock<from||clock>=until;
    const selected=info.tracks.find(row=>row.target.id===target.value)?.target;
    find('sky-dome-context').textContent=info.invalidHandoff?'The originating timeline changed. Return and refresh it.':
      [info.site?.simulation_site?'Holodeck':null,info.site?.name,info.site?.timezone,selected?.name,info.visitLabel].filter(Boolean).join(' · ');
  }
  function framePoints() {
    const site = context().site;
    return frameState?.site===site?.id ? frameState.targets : [];
  }
  function redraw() {
    if (dialog.open && !drawId) drawId=requestAnimationFrame(()=>{
      drawId=null;
      if (dialog.open) paint();
    });
  }

  function axes(az,el) { return axisView(az,el,bearing,tilt); }
  function screen([x,y]) { return [size.w/2+x*size.scale,size.h/2+y*size.scale]; }
  function clearBorder(paths) {
    ctx.beginPath();
    let pen = false;
    for (const [x,y,z] of paths) {
      if (z < -1e-7) {pen=false; continue;}
      if (!pen) ctx.moveTo(...screen([x,y])); else ctx.lineTo(...screen([x,y]));
      pen=true;
    }
    ctx.stroke();
  }
  function paintCell(a,b,lo,hi) {
    const poly=clipped([axes(a,lo),axes(b,lo),axes(b,hi),axes(a,hi)]);
    if (poly.length<3) return;
    ctx.beginPath();
    ctx.moveTo(...screen(poly[0]));
    for (const point of poly.slice(1)) ctx.lineTo(...screen(point));
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  }
  function band([start,end,lo,hi,category]) {
    ctx.fillStyle=colors[category];ctx.strokeStyle=colors[category];ctx.lineWidth=.75;
    const horizontal=Math.ceil((end-start)/7.5), vertical=Math.ceil((hi-lo)/7.5);
    for(let j=0;j<vertical;j++) for(let i=0;i<horizontal;i++) {
      const a=start+(end-start)*i/horizontal, b=start+(end-start)*(i+1)/horizontal;
      paintCell(a,b,lo+(hi-lo)*j/vertical,lo+(hi-lo)*(j+1)/vertical);
    }
  }

  function point(az,el,label,color,r=4) {
    if (!finite(az)||!finite(el)||el<0) return;
    const position=axes(az,el);
    if(position[2]<0) return;
    const [x,y]=screen(position);
    ctx.fillStyle=color;
    ctx.beginPath();ctx.arc(x,y,r,0,TAU);ctx.fill();
    if(label) {
      ctx.font='600 12px system-ui';
      ctx.lineWidth=3;ctx.strokeStyle='#0c1425';ctx.strokeText(label,x+9,y-4);
      ctx.fillText(label,x+9,y-4);
    }
  }
  function paint() {
    const bounds=canvas.getBoundingClientRect();
    const dpr=Math.min(devicePixelRatio||1,2);
    const w=Math.round(bounds.width), h=Math.round(bounds.height);
    if(!w||!h)return;
    size={w,h,scale:Math.min(w,h)*.44};
    if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){
      canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
    }
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.clearRect(0,0,w,h);
    band([0,360,0,90,'unknown']);
    for(const cell of data?.cells||[]) band(cell);
    ctx.lineWidth=1;ctx.strokeStyle='#b2bddd55';
    for(const el of [0,15,30,45,60,75]) {
      if(el===0)ctx.strokeStyle='#d4d9efac';
      else ctx.strokeStyle='#cad0ee45';
      clearBorder(Array.from({length:181},(_,i)=>axes(i*2,el)));
    }
    for(const az of [0,45,90,135,180,225,270,315]) {
      ctx.strokeStyle='#b2bddd55';
      clearBorder(Array.from({length:46},(_,i)=>axes(az,2*i)));
    }
    ctx.font='600 14px system-ui';ctx.textAlign='center';ctx.fillStyle='#f5f4ff';
    for(const [az,label] of [[0,'N'],[90,'E'],[180,'S'],[270,'W']]) {
      const pos=screen(axes(az,0));
      ctx.fillText(label,Math.min(w-12,Math.max(12,pos[0])),Math.min(h-8,Math.max(16,pos[1]-8)));
    }
    ctx.textAlign='start';
    point(0,90,'Zenith','#ececff',2.5);
    for (const el of [15,30,45,60]) point(mod(bearing+195),el,el+'°','#babfe0',1.2);
    for(const frame of find('sky-dome-captures').checked?framePoints():[]) point(frame.before[0],frame.before[1],null,'#c0a0ff',3.5);
    drawTrack();
    if(selection) point(...selection,null,'#fff',5);
  }

  function drawTrack() {
    const info=context(), row=info.tracks.find(row=>row.target.id===target.value);
    if(!row){
      if(find('sky-dome-pointing').checked && currentPointing)point(...currentPointing,'Mount','#cfacf5',4);
      return;
    }
    const showTrack=find('sky-dome-track').checked, showSchedule=find('sky-dome-schedule').checked;
    const samples=row.data.samples;
    const instant=timeValue();
    let active, next;
    const blocks=(info.schedule?.blocks||[]).filter(block=>(!handoff||block.entry_id===info.visitId)&&info.visits?.some(
      visit=>visit.id===block.entry_id && visit.target_id===row.target.id));
    const intervals=intervalsFor(info,row);
    const cuts = [...new Set([
      ...intervals.flatMap(i=>[i.start,i.end]),
      ...blocks.flatMap(block=>[Date.parse(block.start_utc),Date.parse(block.end_utc)]),
    ])].filter(finite).sort((a,b)=>a-b);
    for(let i=1;i<samples.length;i++){
      const a=samples[i-1], b=samples[i];
      const first=Date.parse(a.utc), last=Date.parse(b.utc);
      if(first<=instant&&instant<=last){active=a;next=b;}
      if(!finite(a.azimuth_degrees)||!finite(b.azimuth_degrees))continue;
      const delta=mod(b.azimuth_degrees-a.azimuth_degrees+180)-180;
      const at=t=>{
        const f=(t-first)/(last-first);
        const el=a.altitude_degrees+(b.altitude_degrees-a.altitude_degrees)*f;
        const angular=axes(a.azimuth_degrees+delta*f,el);
        if(el<0)angular[2]=-1;
        return angular;
      };
      const partitions=[first,...cuts.filter(t=>t>first&&t<last),last];
      for(let j=1;j<partitions.length;j++){
        const left=partitions[j-1],right=partitions[j],mid=(left+right)/2;
        const interval=intervals.find(i=>i.start<=mid&&mid<i.end);
        const scheduled=blocks.some(block=>Date.parse(block.start_utc)<=mid && mid<Date.parse(block.end_utc));
        if(!showTrack&&!(showSchedule&&scheduled))continue;
        ctx.lineWidth=showSchedule&&scheduled?4:2;
        ctx.strokeStyle=interval?.state==='obstructed'?'#ff9687':'#ebcafa';
        if(find('sky-dome-clear').checked && interval?.state==='usable')ctx.strokeStyle='#a1ffe3';
        ctx.setLineDash(interval?.state==='unknown'?[3,3]:interval?.state==='obstructed'?[8,3]:[]);
        clearBorder([at(left),at(right)]);ctx.setLineDash([]);
      }
    }
    if(active&&next&&finite(active.azimuth_degrees)&&finite(next.azimuth_degrees)){
      const f=(instant-Date.parse(active.utc))/(Date.parse(next.utc)-Date.parse(active.utc));
      const delta=mod(next.azimuth_degrees-active.azimuth_degrees+180)-180;
      point(mod(active.azimuth_degrees+delta*f),active.altitude_degrees+(next.altitude_degrees-active.altitude_degrees)*f,
        null,'#f5d1ff',4.5);
    }
    if(find('sky-dome-pointing').checked && currentPointing)point(...currentPointing,'Mount','#cfacf5',4);
  }

  function details() {
    const selected=selection, record=data?.record;
    readout.replaceChildren();
    if (!selected) {
      readout.append(node('p','Select a direction to inspect the saved measurements.'));
      return;
    }
    const [az,el]=selected;
    const match=data?.direction?.angles?.every((value,i)=>value===selected[i])?data.direction:null;
    const entered=(record?.regions||[]).filter(r=>{
      const offset=mod(az-r.azimuth);
      return (offset<=r.span+r.uncertainty || offset>=360-r.uncertainty) &&
        el>=r.lower-r.uncertainty&&el<=r.upper+r.uncertainty;
    });
    direction.value=`${az.toFixed(1)}° bearing · ${el.toFixed(1)}° elevation`;
    readout.append(node('p',`${direction.value} · ${match?names[match.state]+' · '+match.reason.replaceAll('_',' '):(context().invalidHandoff||context().revision===null?'Unknown · current survey evidence unavailable':'checking survey direction')}`));
    if(entered.length){
      const list=node('ul');
      for(const r of entered)list.append(node('li',`${names[r.state]} · ${r.azimuth}° + ${r.span}° · elevation ${r.lower}–${r.upper}° · ±${r.uncertainty}°`));
      readout.append(list);
    }
    if(entered.length&&record?.evidence?.frames?.length){
      const links=node('ul');
      for(const id of record.evidence.frames){
        const item=node('li'), open=node('button','Review supporting frame');
        open.type='button';open.onclick=()=>{dialog.close();openFrame(id);};
        const original=node('a',' Download original FITS');original.href='/api/captures/v1/'+id+'/fits';
        item.append(open,original);links.append(item);
      }
      readout.append(node('p','Supporting photographs for this saved survey revision'),links);
    }
  }
  function describe() {
    stats.replaceChildren();
    if(!data)return;
    const label = {measured:'Current survey',absent:'No saved survey',disabled:'Survey excluded from planning',
      invalidated:'Invalidated survey',stale_measurement:'Survey expired at this time',
      before_measurement:'Before the measurement',site_changed:'Survey belongs to an earlier site location',
      instrument_changed:'Telescope placement changed'}[data.status] || data.status;
    state.textContent = `${label} · profile revision ${data.revision}`;
    for (const category of ['clear','obstructed','unknown','uncertain']){
      const entry=node('span',`${names[category]} ${(100*data.steradians[category]/data.denominator).toFixed(1)}%`);
      entry.dataset.state=category;stats.append(entry);
    }
    stats.append(node('p',`Solid angle above ${data.minimum_elevation}° across all bearings · denominator ${data.denominator.toFixed(3)} sr. Uncertainty is included in Unknown.`));
  }

  function targetOptions() {
    const selected=target.value, tracks=context().tracks;
    target.disabled=Boolean(handoff);
    const signature=JSON.stringify(tracks.map(({target:t})=>[t.id,t.name]));
    if(signature===targetList&&target.options.length)return;
    targetList=signature;
    target.replaceChildren(new Option('Choose a calculated target',''));
    for(const {target:t} of tracks)target.add(new Option(t.name,t.id));
    if(tracks.some(r=>r.target.id===selected))target.value=selected;
    else if(tracks.length)target.value=tracks[0].target.id;
  }

  function trackSummary() {
    const info=context(), row=info.tracks.find(row=>row.target.id===target.value), instant=timeValue();
    const intervals=intervalsFor(info,row);
    const active=intervals.find(i=>i.start<=instant&&instant<i.end), next=intervals.find(i=>i.start>instant);
    const lines=[];
    if(active)lines.push(intervalLabels[active.state]+' · '+active.reason);
    else if(row)lines.push('Outside the reviewed time range.');
    if(next)lines.push(`Next at ${siteTime(next.start,info.site,true)} · ${intervalLabels[next.state]} · ${next.reason}`);
    else if(!row)lines.push('No current target trajectory. Review observing windows to calculate it.');
    if(find('sky-dome-pointing').checked&&!currentPointing)lines.push('True bearing is unavailable for the connected mount.');
    const points = framePoints();
    if(find('sky-dome-captures').checked&&points.length)lines.push(`${points.length} saved camera positions shown in encoder coordinates. They supply no angular clearance.`);
    find('sky-dome-target-status').textContent=lines.join(' · ');
    find('sky-dome-weather').textContent=Number.isFinite(instant)?info.weatherAt?.(instant)||'':'';
    renderIntervals(find('sky-dome-intervals'),intervals,info.site,selectTime);
  }

  async function pointing() {
    const {site} = context();
    currentPointing=null;
    if(!find('sky-dome-pointing').checked || !site)return;
    try {
      const response=await fetch('/api/observe/v1',{signal:AbortSignal.timeout(4000),cache:'no-store'});
      if(!response.ok)return;
      const status=await response.json(), pose=status.encoder_report, receipt=data?.record?.evidence?.calibration;
      if(!dialog.open || !find('sky-dome-pointing').checked || context().invalidHandoff || context().site?.id!==site.id || !pose || !finite(pose.azimuth)||!finite(pose.altitude))return;
      if(status.source==='simulator' && site.simulation_site && status.operating_context?.simulator_site===site.simulation_site)
        currentPointing=[pose.azimuth,pose.altitude];
      else if(status.source==='alpaca' && status.mount_link==='verified' && data?.status==='measured' &&
        receipt?.site===site.id && receipt.instrument===status.mount_profile_id &&
        Date.now()>=Date.parse(pose.read_at) && Date.now()-Date.parse(pose.read_at)<30000) {
        currentPointing=[mod(pose.azimuth+receipt.north_offset),pose.altitude];
      }
    } catch {/* Pointing is an optional readout. */}
    finally {trackSummary();redraw();}
  }

  async function update(force=false) {
    if(!dialog.open)return;
    const info=context(), now=timeValue(), elev=minimum.valueAsNumber;
    updateTimeLabel(now);trackSummary();redraw();
    if(!info.site || info.revision===null || !info.csrf || !finite(now) || !finite(elev)||elev<0||elev>89){
      pending?.abort();data=null;currentPointing=null;describe();details();redraw();
      state.textContent=info.invalidHandoff?'Return to the timeline and refresh the observing evidence.':
        'Choose a site, check the minimum elevation, or refresh observing windows to verify the survey.';
      return;
    }
    const cachedTime=Date.parse(data?.at), since=Date.parse(data?.record?.measured_utc), until=Date.parse(data?.record?.expires_utc);
    const sameValidity=[since,until].every(t=>!finite(t)||(now<t)===(cachedTime<t));
    const key=JSON.stringify([info.scope,info.revision,elev,info.siteIdentity]);
    if(!force && requested===key && data && sameValidity)return;
    const requestKey=JSON.stringify([key,now]);
    if(!force&&wanted===requestKey&&pending)return;
    pending?.abort();
    const controller=new AbortController();
    wanted=requestKey;pending=controller;
    data=null;currentPointing=null;describe();details();redraw();
    state.textContent='Checking the survey for this time…';
    try{
      const response=await fetch('/api/obstruction-survey/v1/dome',{
        method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':info.csrf},
        signal:AbortSignal.any([controller.signal,AbortSignal.timeout(6000)]),
        body:JSON.stringify({revision:info.revision,scope:info.scope,at:new Date(now).toISOString(),minimum_elevation:elev,
          site:{latitude:info.site.latitude,longitude:info.site.longitude,elevation_m:info.site.elevation_m??0},direction:selection}),
      });
      if(response.status===409){
        rejectEvidence(info.revision,Error('The obstruction survey changed. Review current observing evidence.'),true);
        return;
      }
      const result=await response.json();
      await verifySite();
      const latest=context();
      if(controller.signal.aborted || !dialog.open || latest.invalidHandoff || latest.revision!==info.revision ||
        latest.scope.site_id!==info.scope.site_id || latest.scope.mode!==info.scope.mode ||
        JSON.stringify(latest.siteIdentity)!==JSON.stringify(info.siteIdentity))return;
      if(!response.ok)throw Error(result.error||'Sky Dome could not be refreshed.');
      data=result;requested=key;
      describe();details();trackSummary();redraw();
    }catch(error){
      if(!controller.signal.aborted&&JSON.stringify(context().siteIdentity)===JSON.stringify(info.siteIdentity)){
        rejectEvidence(info.revision,error);
        if(!context().invalidHandoff)state.textContent=error.message;
      }
    }finally{if(pending===controller)pending=null;}
  }

  function changeView(delta,tiltDelta) {
    bearing=mod(bearing+delta);tilt=Math.min(60,Math.max(0,tilt+tiltDelta));
    const view=`${mod(Math.round(bearing))}° rotation · ${Math.round(tilt)}° tilt`;
    if(viewport.value!==view)viewport.value=view;
    redraw();
  }
  function clearDrag(pointerId=drag?.id) {
    if(!drag||drag.id!==pointerId)return;
    drag=null;
    canvas.classList.remove('dragging');
    if(canvas.hasPointerCapture(pointerId))canvas.releasePointerCapture(pointerId);
  }
  function resetView() {
    clearDrag();
    changeView(-bearing,-tilt);
  }
  function moveView(event) {
    if(!drag||event.pointerId!==drag.id)return;
    const dx=event.clientX-drag.x, dy=event.clientY-drag.y;
    if(!drag.moved&&Math.hypot(dx,dy)<=4)return;
    drag.x=event.clientX;
    drag.y=event.clientY;
    if(!drag.moved){
      drag.moved=true;
      canvas.classList.add('dragging');
    }
    changeView(-dx*.48,-dy*.42);
  }
  canvas.addEventListener('pointerdown',event=>{
    if(!dialog.open||event.button!==0||!event.isPrimary||drag)return;
    drag={id:event.pointerId,x:event.clientX,y:event.clientY,moved:false};
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove',event=>{
    if(event.pointerType==='mouse'&&!(event.buttons&1))clearDrag(event.pointerId);
    else moveView(event);
  });
  canvas.addEventListener('pointerup',event=>{
    if(drag?.id!==event.pointerId)return;
    moveView(event);
    const inspect=!drag.moved;
    clearDrag(event.pointerId);
    if(inspect){
      const rect=canvas.getBoundingClientRect();
      selection=skyDirection((event.clientX-rect.left-size.w/2)/size.scale,(event.clientY-rect.top-size.h/2)/size.scale,bearing,tilt);
      details();redraw();void update(true);
    }
  });
  for(const type of ['pointercancel','lostpointercapture'])
    canvas.addEventListener(type,event=>clearDrag(event.pointerId));
  canvas.addEventListener('keydown',event=>{
    if(event.key==='Home'){event.preventDefault();resetView();return;}
    const delta={ArrowLeft:[-15,0],ArrowRight:[15,0],ArrowUp:[0,-10],ArrowDown:[0,10]}[event.key];
    if(delta){event.preventDefault();changeView(...delta);}
  });
  const resizing=new ResizeObserver(redraw);
  resizing.observe(canvas);
  function open(link=null){
    handoff=link;
    if(link){chosenTime=link.instant;find('sky-dome-pointing').checked=false;}
    find('sky-dome-close').textContent=link?'Back to timeline':'Close';
    find('sky-dome-refresh').textContent=link?'Recheck survey revision':'Refresh observing windows';
    dialog.showModal();targetOptions();changeView(0,0);void update(true);
    watcher=setInterval(()=>{
      if(dialog.open&&!document.hidden){
        void checkAuthority();
        if(find('sky-dome-pointing').checked)void pointing();
      }
    },12000);
  }
  find('sky-dome-show').onclick=()=>open();
  find('sky-dome-close').onclick=()=>dialog.close();
  find('sky-dome-overhead').onclick=resetView;
  find('sky-dome-left').onclick=()=>changeView(-30,0);
  find('sky-dome-right').onclick=()=>changeView(30,0);
  find('sky-dome-tilt').onclick=()=>changeView(0,tilt===0?28:tilt===28?28:-tilt);
  find('sky-dome-refresh').onclick=async()=>{await (handoff?checkAuthority():refresh());await update(true);};
  find('sky-dome-inspect').onclick=()=>{
    const a=find('sky-dome-bearing').valueAsNumber, e=find('sky-dome-elevation').valueAsNumber;
    if(finite(a)&&finite(e)&&a>=0&&a<360&&e>=0&&e<=90){selection=[a,e];details();redraw();void update(true);}
  };
  target.onchange=()=>{updateTimeLabel(timeValue());trackSummary();redraw();};
  for(const id of ['track','clear','schedule'])find('sky-dome-'+id).onchange=redraw;
  find('sky-dome-pointing').onchange=pointing;
  find('sky-dome-captures').onchange=()=>{trackSummary();redraw();};
  minimum.onchange=()=>void update();
  function selectTime(at){
    if(!finite(at))return;
    chosenTime=at;
    updateTimeLabel(timeValue());trackSummary();redraw();clearTimeout(timer);timer=setTimeout(update,160);
  }
  time.oninput=()=>selectTime(Date.parse(context().window?.start?.utc)+Number(time.value));
  time.onkeydown=event=>{
    const delta={ArrowLeft:-1,ArrowDown:-1,ArrowRight:1,ArrowUp:1,PageDown:-15,PageUp:15}[event.key];
    if(!delta||time.disabled)return;
    event.preventDefault();
    const {window}=context();
    selectTime(Math.max(Date.parse(window.start.utc),Math.min(Date.parse(window.end.utc),timeValue()+delta*60000)));
  };
  find('sky-dome-now').onclick=()=>{
    const site=context().site;
    selectTime(site?.simulation_site?Date.parse(site.simulated_at):Date.now());
  };
  dialog.addEventListener('close',()=>{
    const link=handoff, at=chosenTime;
    handoff=null;
    clearDrag();
    clearTimeout(timer);clearInterval(watcher);pending?.abort();data=null;requested='';currentPointing=null;
    if(link){chosenTime=null;link.onReturn(at);}
  });
  document.addEventListener('asterielle:survey-frames',event=>{
    frameState=event.detail;trackSummary();redraw();
  });
  return {open,sync(){if(dialog.open){targetOptions();void update();}}};
}

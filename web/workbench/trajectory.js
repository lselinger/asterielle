// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {trajectoryPlot, observingMarker, sampleAltitude, planTargetStyles} from '/celestial-trajectory.js';
import {altitudeShape as shape} from '/night-timeline.js';
import {formatDuration,visitGoalSeconds,acquisitionTargetId,observingDesignation,observingObjectives,acceptedVisits} from '/planner-model.js';

const element=(tag,text)=>{const node=document.createElement(tag);if(text)node.textContent=text;return node;};

export function createTrajectoryWidget(root, request) {
  root.classList.add('trajectory-widget');
  const control=element('select');
  control.setAttribute('aria-label','Trajectory display');
  control.append(new Option('Active target','compact'),new Option('Whole night','night'));
  const range=element('button','0–90°');range.type='button';range.setAttribute('aria-label','Full altitude range');range.setAttribute('aria-pressed','false');
  const toolbar=element('div');toolbar.className='trajectory-controls';toolbar.append(control,range);
  const state=element('p'), plotHost=element('div'), legend=element('p'), stats=element('p');
  state.setAttribute('role','status');
  state.className='trajectory-state';stats.className='trajectory-integration';plotHost.className='trajectory-chart';
  root.append(toolbar,state,stats,plotHost,legend);
  let latest=[],key='',ticket=0,data=null,error='',fullRange=false;
  control.onchange=()=>update(...latest);
  range.onclick=()=>{fullRange=!fullRange;range.textContent=fullRange?'−90–90°':'0–90°';range.setAttribute('aria-pressed',String(fullRange));update(...latest);};

  async function update(snapshot,plan,settings) {
    latest=[snapshot,plan,settings];
    if(!root.isConnected)return;
    const active=observingMarker(snapshot),context=snapshot?.operating_context,sim=context?.mode==='simulator';
    const virtual=sim?context.simulator_telemetry:null;
    const now=sim?Date.parse(virtual?.simulated_at):Date.now();
    const site=sim?context.simulator_planning_sites?.[context.simulator_site]:settings?.sites?.find(s=>s.id===settings.active_site_id);
    const targetStyle=planTargetStyles((plan?.items||[]).map(item=>item.target_id));
    const candidate=plan?.schedule?.context;
    const matchesSite=site&&candidate?.site&&['latitude','longitude','timezone'].every(k=>site[k]===candidate.site[k]);
    const whole=control.value==='night';
    const savedWindow=whole&&matchesSite&&Date.parse(candidate.start_utc)<=now&&now<=Date.parse(candidate.end_utc);
    const epoch=Math.floor(now/3600000)*3600000;
    const start=savedWindow?Date.parse(candidate.start_utc):epoch-(whole?3:1)*3600000;
    const end=savedWindow?Date.parse(candidate.end_utc):epoch+(whole?5:2)*3600000;
    const ids=[...new Set([...(whole?(plan?.items||[]).map(acquisitionTargetId):[]),active?.target.id].filter(Boolean))];
    if(ids.length>20){const current=active?.target.id;const keepActive=current&&ids.indexOf(current)>=20;ids.length=keepActive?19:20;if(keepActive)ids.push(current);}
    const next=JSON.stringify([site,start,end,ids]);
    state.textContent=active?`${active.stage} · ${active.target.name} · ${sim?'Holodeck':'Observatory'}`:'No verified active target';
    if(site&&Number.isFinite(now)){
      const clock=new Intl.DateTimeFormat('en',{timeZone:site.timezone,hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'shortOffset'});
      state.textContent+=` · Now ${clock.format(now)}`;
    }
    const counts=active?.stage==='Tracking confirmed'?snapshot.stats:null;
    if(active)state.style.setProperty('--active-color',targetStyle(active.target.id).color);else state.style.removeProperty('--active-color');
    stats.textContent=Number.isFinite(counts?.integration_seconds)?`Accepted integration ${formatDuration(counts.integration_seconds)} · ${counts.accepted??'—'} accepted · ${counts.rejected??'—'} rejected`:'Accepted integration unavailable';
    if(next!==key){
      key=next;data=null;error='';const id=++ticket;
      if(site&&ids.length&&Number.isFinite(now)){
        const location={latitude:site.latitude,longitude:site.longitude,timezone:'UTC'};
        if(Number.isFinite(site.elevation_m))location.elevation_m=site.elevation_m;
        const utc=new Date(start).toISOString();
        try {
          const result=await request('/api/visibility/v1/calculate',{site:location,
            session:{date:utc.slice(0,10),time:utc.slice(11,16),
              duration_minutes:(end-start)/60000,minimum_altitude:0,sectors:['N','NE','E','SE','S','SW','W','NW']},target_ids:ids});
          if(ticket!==id)return;
          data=result;
        } catch (problem) {
          if(ticket!==id)return;
          error=problem?.message?.includes('Original acquisition centre unavailable')
            ? problem.message : 'Trajectory calculation unavailable. Change the display or target to retry.';
        }
        return update(...latest);
      }
    }
    if(!data){
      plotHost.replaceChildren(element('p',error||(!site?'Observing site unavailable':!ids.length?'Select an observing target or choose Whole night to show plan targets.':'Calculating trajectories…')));
      legend.textContent='';return;
    }
    const draw=trajectoryPlot({start,end,timezone:site.timezone,title:'Calculated altitude trajectories and current time',ticks:whole?6:3,fullRange});
    const tracks=data.targets.filter(row=>row.status==='calculated'&&row.samples?.length);
    const labels=[], sky=draw.layer();draw.svg.append(sky);
    for(const row of tracks){
      const current=row.id===active?.target.id;
      const style=targetStyle(row.id);
      sky.append(draw.curve(row,row.id,{stroke:style.color,'stroke-dasharray':style.dash,class:current?'whole-altitude-curve trajectory-active':'whole-altitude-curve',opacity:current?1:.53,'data-trajectory-target':row.id}));
      labels.push({id:row.id,name:(current?active.target.name:row.name||row.id)+(row.samples.every(sample=>sample.altitude_degrees<0)?' · Below horizon':'')});
    }
    if(now>=start&&now<=end){
      draw.svg.append(shape('line',{x1:draw.x(now),x2:draw.x(now),y1:28,y2:240,class:'trajectory-now'}));
      const track=tracks.find(row=>row.id===active?.target.id),alt=track?sampleAltitude(track.samples,now):null;
      if(alt!==null&&(fullRange||alt>=0)){
        const color=targetStyle(track.id).color;
        const x=draw.x(now),y=draw.y(alt);
        draw.svg.append(active.stage==='Tracking confirmed'
          ?shape('circle',{cx:x,cy:y,r:8,fill:color,color,class:'trajectory-orb','data-active-target':track.id})
          :shape('rect',{x:x-5,y:y-5,width:10,height:10,fill:active.stage==='Acquiring'?color:'none',stroke:color,transform:`rotate(45 ${x} ${y})`}));
        state.textContent+=` · ${alt.toFixed(1)}° calculated`;
      }else if(alt!==null){state.textContent+=` · ${alt.toFixed(1)}° · Below horizon`;}
    }
    plotHost.replaceChildren(draw.svg);
    legend.replaceChildren(document.createTextNode(labels.length?'Calculated sky: ':'No calculated curves for this window'));
    for(const label of labels){
      const item=element('span',label.name);
      item.style.setProperty('--target-color',targetStyle(label.id).color);
      item.className='trajectory-key';legend.append(item);
    }
  }
  return update;
}

const validCount=value=>Number.isFinite(value)&&value>=0;

// The observing endpoint carries a session target and a verified field separately.
// Neither the commanded target nor expiry of a plan window confirms an exposure.
export function planSession(snapshot) {
  if(!snapshot)return {label:'Unavailable'};
  const virtual=snapshot.operating_context?.mode==='simulator';
  if(!snapshot.source)return {label:'Idle'};
  if(snapshot.source!==(virtual?'simulator':'alpaca'))return {label:'Unavailable'};
  const sequence=snapshot.observing_sequence||{};
  const target=snapshot.observing_target;
  const stats=snapshot.id&&target?.id?snapshot.stats:null;
  const verified=snapshot.tracking===true&&snapshot.mount_link==='verified'&&
    snapshot.verified_field_target?.id===target?.id&&target?.id&&
    (!virtual||snapshot.acquired_target===target.id);
  if(snapshot.phase==='disconnected')return {label:'Idle'};
  if(snapshot.id&&snapshot.recorded_outcome==='completed')return {label:'Completed',target,stats};
  if(['stopping','action_required','failed'].includes(snapshot.phase)||
     (snapshot.id&&(snapshot.phase==='stopped'||['stopped','incomplete'].includes(snapshot.recorded_outcome)))){
    return {label:'Interrupted',target,stats};
  }
  if(sequence.slew==='active')return {label:'Slewing',target:snapshot.commanded_target||target,destination:true};
  if(sequence.centre==='active'||snapshot.phase==='acquiring')return {label:'Centring',target,destination:true};
  if(snapshot.phase==='imaging'){
    return verified?{label:'Acquiring',target,stats,marker:true}:{label:'Unavailable',target};
  }
  if(verified&&!['preparing','stowing','deploying','disconnecting'].includes(snapshot.phase)){
    return {label:'Tracking',target,stats,marker:true};
  }
  return {label:snapshot.phase==='imaging'?'Unavailable':'Idle'};
}

function planWindows(plan) {
  const items=new Map(plan.items.map(item=>[item.id,item]));
  return (plan.schedule?.blocks||[]).flatMap(block=>{
    const item=items.get(block.entry_id);
    return item?[{item,start:Date.parse(block.start_utc),end:Date.parse(block.end_utc)}]:[];
  }).sort((a,b)=>a.start-b.start);
}

export function createTonightPlan(root, request, pictures, catalogueNames) {
  root.classList.add('tonight-plan');
  const heading=element('div'), status=element('span'), target=element('h3'), context=element('small');
  heading.className='tonight-heading';status.className='tonight-state';status.setAttribute('role','status');
  const hero=element('div'), photo=element('div'), metrics=element('div');
  hero.className='tonight-hero';photo.className='tonight-photo';metrics.className='tonight-metrics';
  const readouts=element('dl'), progress=element('progress'), note=element('small');
  const values=['Accepted integration','Integration goal','Accepted frames'].map(label=>{
    const group=element('div'), value=element('dd','—');
    group.append(element('dt',label),value);readouts.append(group);return value;
  });
  progress.setAttribute('aria-label','Accepted integration toward plan goal');
  metrics.append(readouts,progress,note);hero.append(photo,metrics);
  heading.append(status,target,context);
  const plot=element('div'), windows=element('ul'), next=element('small');
  plot.className='tonight-chart';windows.className='tonight-windows';next.className='tonight-next';
  root.append(heading,hero,plot,windows,next);
  let photoId,windowKey,paintKey,queryKey,generation=0,geometry,problem=false,expiry,latest;
  const names=new Map(),resolvedFields=new Map();
  const set=(node,value)=>{if(node.textContent!==value)node.textContent=value;};

  function update(snapshot,plan,settings,nowWall=Date.now()) {
    latest=[snapshot,plan,settings,nowWall];
    clearTimeout(expiry);
    if(!root.isConnected)return;
    // Polling normally arrives every two seconds. Expire the last read even
    // when a pending request prevents the next polling cycle from starting.
    if(snapshot){
      const remaining=6500-(Date.now()-nowWall);
      if(remaining<=0)snapshot=null;
      else expiry=setTimeout(()=>update(null,plan,settings,nowWall),remaining);
    }
    const session=planSession(snapshot), activeId=session.target?.id;
    const sim=snapshot?.operating_context?.mode==='simulator';
    const operating=snapshot?.operating_context;
    const saved=plan?.schedule?.context;
    const now=sim?Date.parse(operating.simulator_telemetry?.simulated_at):snapshot?Date.now():NaN;
    const site=saved?.site||(sim?operating.simulator_planning_sites?.[operating.simulator_site]:
      settings?.sites?.find(s=>s.id===settings.active_site_id));
    const activeSite=sim?operating.simulator_planning_sites?.[operating.simulator_site]:
      settings?.sites?.find(s=>s.id===settings.active_site_id);
    const sameSite=site&&activeSite&&['latitude','longitude','timezone'].every(key=>site[key]===activeSite[key]);
    const clock=Number.isFinite(now)&&sameSite?now:NaN;
    const entries=plan?.items||[], matches=entries.filter(item=>acquisitionTargetId(item)===activeId);
    const objectives=observingObjectives(plan),objective=objectives.find(group=>group.id===activeId);
    const link=snapshot?.plan_visit;
    const linked=link?.plan===plan?.id&&link?.session===snapshot?.id?
      matches.find(item=>item.id===link.entry):null;
    const goal=linked?visitGoalSeconds(linked):objective?.requested??null;
    const totals=acceptedVisits(plan,snapshot,id=>id===activeId?session.target:resolvedFields.get(id));
    const credit=objective?.visits.map(item=>totals.get(item.id)).filter(Boolean)||[];
    const objectiveSeconds=credit.reduce((sum,value)=>sum+value.seconds,0);
    const visitCredit=linked&&totals.get(linked.id);
    const integration=session.stats?.integration_seconds, frames=session.stats?.accepted;
    set(status,session.label);
    set(target,session.target?.name||'No verified active target');
    set(context,session.destination?'Commanded destination · position unverified':
      activeId?[observingDesignation(session.target),sim?'Holodeck':''].filter(Boolean).join(' · '):'');
    set(values[0],validCount(integration)?formatDuration(integration):'—');
    set(values[1],goal!==null?formatDuration(goal):'—');
    set(values[2],Number.isInteger(frames)&&frames>=0?String(frames):'—');
    progress.hidden=!(goal>0&&visitCredit);
    if(!progress.hidden){progress.max=goal;progress.value=Math.min(visitCredit.seconds,goal);}
    set(note,visitCredit?`Visit ${objective.visits.indexOf(linked)+1} · ${formatDuration(visitCredit.seconds)} accepted · ${formatDuration(objectiveSeconds)} verified across this objective`:
      session.stats?'Session totals · visit association unavailable':
      session.label==='Unavailable'?'Waiting for a verified session readback':'');
    if(session.target?.id)resolvedFields.set(session.target.id,session.target);
    if(photoId!==activeId){
      photoId=activeId;photo.replaceChildren();
      if(activeId){
        // Keep the host for each asynchronous render separate from newer targets.
        const host=element('div');photo.append(host);
        void pictures.thumbnail({...session.target,id:activeId.replace(/^previous:/,'')},host);
      }
    }

    const blocks=planWindows(plan||{items:[]});
    const future=Number.isFinite(clock)?blocks.filter(block=>block.start>clock).slice(0,2):[];
    const upcoming=future[0];
    const prior=Number.isFinite(clock)?blocks.filter(block=>block.end<=clock).at(-1):null;
    const current=Number.isFinite(clock)?blocks.find(block=>block.start<=clock&&clock<block.end):null;
    const sessionBlock=linked&&blocks.find(block=>block.item.id===linked.id);
    const style=planTargetStyles(objectives.map(group=>group.id));
    const name=item=>{
      const id=acquisitionTargetId(item),group=objectives.find(group=>group.id===id);
      const title=names.get(id)||names.get(item.target_id)||catalogueNames.get(item.target_id)||
        observingDesignation({id:item.target_id});
      return group?.visits.length>1?title+' · Visit '+(group.visits.indexOf(item)+1):title;
    };
    if(activeId)names.set(activeId,session.target.name||observingDesignation(session.target));
    const time=site?new Intl.DateTimeFormat('en',{timeZone:site.timezone,hour:'2-digit',minute:'2-digit',hourCycle:'h23'}):null;
    set(next,upcoming?'Next scheduled · '+name(upcoming.item)+' · '+time.format(upcoming.start):
      blocks.length?(Number.isFinite(clock)?'No upcoming scheduled window':'Schedule clock unavailable for this site'):'No saved acquisition windows');

    const shown=[...new Set(Number.isFinite(clock)?[prior,sessionBlock,current,...future].filter(Boolean):blocks.slice(0,3))]
      .sort((a,b)=>a.start-b.start);
    const rows=shown.map(block=>{
      const label=block===sessionBlock&&['Acquiring','Slewing','Tracking','Completed','Interrupted','Centring'].includes(session.label)?'Session '+session.label.toLowerCase():
        block===current?'Scheduled now':block.end<=clock?'Window ended':block.start>clock?'Upcoming':'Scheduled';
      return [block,label,name(block.item),block===sessionBlock||block===current||(!sessionBlock&&!current&&block===shown[0])];
    });
    const rowKey=JSON.stringify(rows);
    if(rowKey!==windowKey){
      windowKey=rowKey;
      windows.replaceChildren(...rows.map(([block,label,title,priority])=>{
        const li=element('li');
        li.style.setProperty('--target-color',style(acquisitionTargetId(block.item)).color);
        li.dataset.priority=String(priority);
        li.append(element('strong',title),element('small',label+' · '+time.format(block.start)+'–'+time.format(block.end)));
        const art=element('div');art.className='tonight-window-photo';li.append(art);
        void pictures.thumbnail({id:block.item.target_id,name:title},art);
        return li;
      }));
    }

    const hour=Math.floor(clock/3600000)*3600000;
    const start=saved?Date.parse(saved.start_utc):hour-3600000;
    const end=saved?Date.parse(saved.end_utc):hour+7200000;
    const ids=[...new Set([activeId,...shown.map(block=>acquisitionTargetId(block.item)),...objectives.map(group=>group.id)].filter(Boolean))].slice(0,20);
    const key=JSON.stringify([site,start,end,ids]);
    if(key!==queryKey){
      queryKey=key;const ticket=++generation;geometry=null;problem=false;paintKey=null;
      if(site&&ids.length&&Number.isFinite(start)&&end>start){
        const utc=new Date(start).toISOString();
        const minute=Date.parse(utc.slice(0,16)+'Z');
        const location={latitude:site.latitude,longitude:site.longitude,timezone:'UTC'};
        if(Number.isFinite(site.elevation_m))location.elevation_m=site.elevation_m;
        request('/api/visibility/v1/calculate',{site:location,
          session:{date:utc.slice(0,10),time:utc.slice(11,16),
            duration_minutes:Math.ceil((end-minute)/60000),minimum_altitude:0,sectors:['N','NE','E','SE','S','SW','W','NW']},target_ids:ids})
          .then(result=>{
            if(ticket!==generation)return;
            geometry=result;
            for(const row of result.targets){if(row.name)names.set(row.id,row.name);}
            update(...latest);
          }).catch(()=>{
            if(ticket!==generation)return;
            problem=true;update(...latest);
          });
      }
    }
    if(!geometry){
      set(plot,problem?'Calculated trajectory unavailable':!site?'Observing site unavailable':
        !ids.length?'Add targets in Mission Control':!Number.isFinite(start)?'Save an observing window or connect a session':'Calculating trajectories…');
      return;
    }
    const minute=Math.floor(clock/60000);
    const drawing=JSON.stringify([key,minute,activeId,session.marker,blocks,entries.map(item=>item.target_id)]);
    if(drawing===paintKey)return;
    paintKey=drawing;
    const chart=trajectoryPlot({start,end,timezone:site.timezone,title:'Calculated trajectories, saved acquisition windows and current time'});
    const layer=chart.layer();chart.svg.append(layer);
    for(const block of blocks){
      layer.append(shape('rect',{x:chart.x(block.start),y:28,width:chart.x(block.end)-chart.x(block.start),height:212,
        fill:style(acquisitionTargetId(block.item)).color,opacity:.16}));
    }
    const tracks=geometry.targets.filter(row=>row.status==='calculated'&&row.samples?.length);
    for(const row of tracks){
      const colour=style(row.id);
      layer.append(chart.curve(row,row.id,{stroke:colour.color,'stroke-dasharray':colour.dash,
        opacity:row.id===activeId&&session.marker?1:.68}));
    }
    if(clock>=start&&clock<=end){
      const x=chart.x(clock);
      const plottedTime=new Intl.DateTimeFormat('en',{
        timeZone:site.timezone,hour:'2-digit',minute:'2-digit',second:'2-digit',
        hourCycle:'h23',timeZoneName:'short',
      }).format(clock);
      const now=shape('g');
      const tooltip=shape('title');
      tooltip.textContent='Now · '+plottedTime;
      now.append(tooltip,
        shape('line',{x1:x,x2:x,y1:28,y2:240,stroke:'transparent','stroke-width':14,
          'vector-effect':'non-scaling-stroke','pointer-events':'stroke'}),
        shape('line',{x1:x,x2:x,y1:28,y2:240,class:'trajectory-now'}));
      chart.svg.setAttribute('aria-label','Calculated trajectories and saved acquisition windows. '+tooltip.textContent);
      const track=session.marker&&tracks.find(row=>row.id===activeId);
      const altitude=track?sampleAltitude(track.samples,clock):null;
      if(altitude!==null&&altitude>=0){
        const color=style(activeId).color;
        now.append(shape('circle',{cx:x,cy:chart.y(altitude),r:7,fill:color,color,
          class:'trajectory-orb','data-active-target':activeId}));
      }
      layer.append(now);
    }
    plot.replaceChildren(chart.svg);
  }
  return update;
}

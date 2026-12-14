// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {trajectoryPlot, observingMarker, sampleAltitude, planTargetStyles} from '/celestial-trajectory.js';
import {altitudeShape as shape} from '/night-timeline.js';
import {formatDuration,acquisitionTargetId} from '/planner-model.js';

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

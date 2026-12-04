// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sampleAge} from '/sample-age.js';
import {circularControl} from '/circular-control.js';
/* One explicit virtual command per click. Real finite axis steps reuse the backend Survey/AxisPulse owner; no device timer here. */
const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
export function remoteControl({api,context,accept,acceptHardware=accept,host:providedHost}){
 const host=providedHost||document.getElementById('remote-panel');if(!host)return {paint(){}};
 host.innerHTML='<p class="eyebrow">YOUR TELESCOPE, AT HAND</p><h2>Remote control</h2><p id="remote-source" class="tag"></p><p id="remote-identity"></p><p id="remote-status" role="status">Reading backend state…</p><p id="remote-position" class="small"></p><div class="remote-controls"><label>Movement speed · simulator steps<select id="remote-speed"><option value="slow">Fine · 0.1° per click</option><option value="medium">Medium · 0.5° per click</option><option value="fast">Coarse · 1.5° per click</option></select></label><div class="remote-pad" role="group" aria-label="Finite simulated Alt/Az nudges"></div><div class="remote-actions"></div></div><p id="remote-reason" class="small"></p><figure class="remote-preview" hidden><img class="scientific-media" alt="Existing synthetic galaxy illustration; not a telescope observation"><figcaption>Illustrated simulator preview · static, not a view of the nudged coordinates.</figcaption></figure><details class="remote-facts"><summary>Position, tracking & ownership details</summary><dl id="remote-facts"></dl></details><details class="remote-options"><summary>Simulation scenarios & control limits</summary><label>Simulated ownership / activity<select id="remote-scenario"><option value="ready">Known idle simulator</option><option value="disconnected">Disconnected simulator</option><option value="stale">Stale simulator state</option><option value="unknown_owner">Unknown simulated owner</option><option value="external_busy">Synthetic external activity</option></select></label><p>One finite step per click. Holding a button never repeats. These virtual Alt/Az steps have no Seestar axis mapping. Stop simulator does not abort a real mount or camera. Official-app activity cannot be reliably detected. Native S30 Pro arm opening has separate supervised controls. Directional movement and motor abort remain unqualified.</p><a href="/#equipment">Equipment & cached device state</a></details>';
 host.classList.add('telescope-controller');
 const $=id=>host.querySelector('#'+id);let pending=false,unknown=false,last=null,message='',generation=0;
 const buttons=[];
 function button(label,command,extra={},cls=''){
  const b=node('button',label);b.type='button';b.disabled=true;b.className=cls;b.dataset.remoteCommand=command;
  b.onkeydown=event=>{if(event.repeat&&['Enter',' '].includes(event.key))event.preventDefault();};
  b.onclick=()=>send(command,typeof extra==='function'?extra():extra);buttons.push(b);return b;
 }
 const pad=host.querySelector('.remote-pad');
 for(const [direction,label]of [['NW','↖'],['N','↑'],['NE','↗'],['W','←'],['stop','Stop'],['E','→'],['SW','↙'],['S','↓'],['SE','↘']]){
  const b=direction==='stop'?button('Stop simulator','stop',{},'remote-stop'):button(label,'nudge',()=>({direction,speed:$('remote-speed').value}));
  if(direction!=='stop')b.dataset.direction=direction;
  if(direction!=='stop')b.setAttribute('aria-label','Nudge '+({N:'up (virtual altitude +)',S:'down (virtual altitude −)',E:'right (virtual azimuth +)',W:'left (virtual azimuth −)',NW:'up and left',NE:'up and right',SW:'down and left',SE:'down and right'}[direction])+' in simulator');pad.append(b);
 }
 circularControl(pad);
 const liveControls=node('a','Open Live View controls');liveControls.href='/?view=live';liveControls.className='button compact';pad.after(liveControls);
 const axes=node('div');axes.className='remote-axes';axes.innerHTML='<div>AZ <strong data-axis-az>—</strong><small>Unavailable</small></div><div>ALT <strong data-axis-alt>—</strong><small>Unavailable</small></div>';pad.before(axes);
 const actions=host.querySelector('.remote-actions');host.querySelector('.remote-controls').prepend(actions);actions.append(button('Deploy simulator','deploy'),button('Stow simulator','park'),button('Toggle simulated tracking','tracking',()=>({enabled:!last?.tracking})));
 $('remote-scenario').onchange=()=>send('scenario',{scenario:$('remote-scenario').value});
 async function send(command,extra){
  const c=context();if(!c.simulation)return sendReal(command,extra);if(pending||!c.simulation||!c.fresh||!last||unknown)return;
  const body={action:'remote_simulation',source:'synthetic_fixture',control_id:last.control_id,revision:last.revision,command,...extra};
  const origin=document.activeElement,token=++generation;pending=true;message='Applying one simulator action…';paint();
  try{const data=await api('/api/imaging/v1',body);if(token!==generation)return;accept(data);message=data.remote.last_action||'Simulator action complete.';}
  catch(e){if(token!==generation)return;if([400,403,409].includes(e.status))message=e.message;else{unknown=true;message='Outcome UNKNOWN. No retry was sent. Read simulator state before continuing.';}}
  finally{pending=false;paint();if(document.activeElement===document.body&&origin?.matches('button')&&!origin.disabled)origin.focus({preventScroll:true});}
 }
 const preview=host.querySelector('.remote-preview');document.querySelector('.scientific-viewer .imaging-section-heading')?.after(preview);
 const refresh=node('button','Read simulator state');refresh.type='button';refresh.onclick=async()=>{
  if(!context().simulation){try{acceptHardware(await api('/api/telescopes/v1'));unknown=false;message='Backend state read. No movement repeated.';}catch(e){message=e.message;}paint();return;}
  if(pending)return;pending=true;paint();try{const result=await api('/api/imaging/v1');accept(result);unknown=false;message='Simulator state read. No action repeated.';}catch{message='State remains unavailable. No movement request was sent.';}finally{pending=false;paint();}
 };host.querySelector('.remote-options').append(refresh);
 const readReal=node('button','Read backend state');readReal.type='button';readReal.onclick=()=>refresh.onclick();host.querySelector('.remote-controls').after(readReal);readReal.dataset.realRead='';
 const manual=node('section');manual.id='manual-attendance';
 const attendance=node('label'),attended=node('input');attended.type='checkbox';attendance.id='remote-attendance';attendance.className='check-label';attendance.append(attended,document.createTextNode(' Attended · level Alt/Az · arm/base/cables clear · no other controller.'));
 const qualification=node('details'),qLabel=node('label'),qualify=node('input');qualify.type='checkbox';qLabel.className='check-label';qLabel.append(qualify,document.createTextNode(' Attended qualification of an unqualified direction/step'));
 qualification.append(node('summary','Qualification & measured movement details'),qLabel,node('p','Qualification is limited to 16 attempts / 3° total travel per armed backend. Two successful real readbacks qualify each direction/step. These are mount encoder measurements, not geographic pointing or celestial alignment. Diagonals are unavailable.'));
 const measured=node('p');measured.id='manual-measured';measured.setAttribute('role','status');
 const recovery=node('button','Verify stationary & reconcile');recovery.type='button';recovery.onclick=()=>{if(attended.checked&&window.confirm('Confirm the telescope is stationary without warning. This reads current mount state only, preserves the original movement receipt and never repeats the movement.'))sendReal('reconcile');};
 const receipt=node('pre');receipt.id='manual-receipt';qualification.append(measured,receipt);
 manual.append(recovery,qualification);host.querySelector('.remote-controls').before(attendance,manual);
 let realPending=0,stopPending=false,modeKey='',modeSimulation=null,hold=null,holdUsed=false;
 const bounded=document.createElement('input');bounded.type='checkbox';bounded.dataset.boundedJoystick='';const boundedLabel=node('label');boundedLabel.className='check-label';boundedLabel.append(bounded,document.createTextNode(' Bounded joystick test · one qualified azimuth pulse, up to 0.25° at 0.1°/s; release stops. No repeat or proportional rate.'));manual.prepend(boundedLabel);
 function releaseHold(){if(!hold)return;hold.released=true;if(hold.operationId&&!hold.stopSent){hold.stopSent=true;sendReal('stop',{hold});}}
 bounded.onchange=()=>{if(!bounded.checked)releaseHold();};
 pad.addEventListener('openseestar:joystick-intent',event=>{const d=event.detail,c=context();if(bounded.checked&&!c.simulation)host.querySelector('.joystick-note').textContent='BOUNDED AZ TEST · FIXED 0.1°/s · ONE PULSE · RELEASE TO STOP';
  if(!d.engaged){releaseHold();holdUsed=false;return;}
  const direction=Math.abs(d.x)>=2*Math.abs(d.y)&&Math.abs(d.x)>.25?(d.x>0?'E':'W'):null;
  if(holdUsed){if(!direction||direction!==hold?.direction)releaseHold();return;}
  const key=direction==='E'?'0:0.25':'0:-0.25';
  if(!bounded.checked||!direction||c.simulation||c.manual?.qualification_profile_id!==c.profile?.id||(c.manual?.qualified_steps?.[key]||0)<2||pad.querySelector(`[data-direction=${direction}]`)?.disabled)return;
  holdUsed=true;hold={profileId:c.profile.id,direction,released:false,stopSent:false};sendReal('nudge',{direction,hold});
 });
 window.addEventListener('pagehide',releaseHold);
 const mappings={E:[0,1],W:[0,-1],N:[1,1],S:[1,-1]};
 const choices={slow:.1,probe:.25,medium:.5,fast:1.5};
 function prepareMode(c){
  const key=(c.simulation?'sim:':'real:')+(c.profile?.id||'');
  if(key===modeKey)return;
  releaseHold();bounded.checked=false;modeKey=key;generation++;unknown=false;message='';attended.checked=false;qualify.checked=false;
  if(modeSimulation!==c.simulation){
   modeSimulation=c.simulation;
   $('remote-speed').replaceChildren(...Object.entries(choices).filter(([key])=>!c.simulation||key!=='probe').map(([key,value])=>{const o=node('option',`${value}° per click`);o.value=key;return o;}));
   if(!c.simulation)for(const o of $('remote-speed').options)if(o.value!=='probe'){o.disabled=true;o.textContent+=' · unqualified';}
   $('remote-speed').value=c.simulation?'slow':'probe';
   $('remote-speed').parentElement.firstChild.textContent=c.simulation?'Movement speed · simulator steps':'Movement increment · reported mount degrees';
  }
 }
 async function sendReal(command,extra={}){
  const c=context(),m=c.manual,p=c.profile;
  const stopping=command==='stop';
  if(!stopping&&(c.simulation||!m?.manual_control||!m.enabled||!p||!c.hardwareFresh))return;
  if(stopping&&!extra.hold&&(c.simulation||!m?.manual_control||!m.enabled||!p))return;
 if(stopping&&stopPending||!stopping&&realPending)return;
  let body;
  if(stopping||command==='reconcile'){
   if(!extra.hold&&(m.profile_id!==p.id||!m.id))return;
   body={action:stopping?'manual_stop':'manual_reconcile',id:extra.hold?.profileId||p.id,operation_id:extra.hold?.operationId||m.id,...(stopping?{}:{stationary_no_warning:true})};
  }else{
   const direction=mappings[extra.direction];if(command!=='nudge'||!direction||!attended.checked||unknown)return;
   body={action:'manual_step',id:p.id,axis:direction[0],degrees:(extra.hold ? .25 : choices[$('remote-speed').value])*direction[1],attended:true,clearance_confirmed:true,no_other_controller:true,qualify:extra.hold?false:qualify.checked};
  }
  const origin=document.activeElement,key=modeKey;realPending++;if(stopping)stopPending=true;message=stopping?'Requesting zero rate on this manual axis…':'Submitting one bounded manual action…';paint();
  try{const data=await api('/api/telescopes/v1',body);if(extra.hold&&!stopping){const operation=data.survey;if(operation?.profile_id===extra.hold.profileId&&operation.id){extra.hold.operationId=operation.id;if(extra.hold.released||key!==modeKey||!host.isConnected||document.hidden){extra.hold.released=true;if(!extra.hold.stopSent){extra.hold.stopSent=true;sendReal('stop',{hold:extra.hold});}}}}if(key!==modeKey||context().simulation)return;acceptHardware(data);message='';}
  catch(e){if(key!==modeKey)return;if(stopping){unknown=true;message='Stop request unconfirmed. Keep clear; inspect the backend receipt and stationary readbacks before recovery.';}else if([400,403,409].includes(e.status))message=e.message;else{unknown=true;message='Response lost; no movement was repeated. Read backend state. Use Stop axis if movement may still be active.';}}
  finally{realPending--;if(stopping)stopPending=false;paint();if(document.activeElement===document.body&&origin?.matches('button')&&!origin.disabled)origin.focus({preventScroll:true});}
 }
 function paintReal(c){
  const m=c.manual,p=c.profile,matching=m?.profile_id===p?.id,active=matching&&!['idle','complete','blocked','stopped'].includes(m.phase),busy=active&&!['uncertain','interrupted'].includes(m.phase),enabled=m?.manual_control&&m.enabled;
  const mount=p?.hardware_capabilities?.devices.find(d=>d.device_type==='telescope'&&d.number===0),n=p?.native_arm;
  const nativeAge=Date.now()-Date.parse(n?.observed_at||'');
  const pose=n?.native_state;const reasons=[];
  if(!enabled)reasons.push('Real manual control is not armed in this backend.');
  if(!c.hardwareFresh)reasons.push('Backend state unavailable.');
  if(mount?.connected!==true||mount?.connection_state!=='connected')reasons.push('Mount connection is disconnected, stale or unverified.');
  if(!mount?.owned)reasons.push('Connect a locally owned mount in Equipment; observation alone does not grant control.');
  if(!pose||pose.close!==false||pose.equ_mode!==false||pose.tracking!==false||!Number.isFinite(nativeAge)||nativeAge<0||nativeAge>=30000)reasons.push('Read fresh native status: arm open, Alt/Az, tracking off.');
  if(n?.busy||n?.unsafe)reasons.push('Finish or reconcile native arm/focus work first.');
  if(!attended.checked)reasons.push('Confirm attended clearance.');
  if(active)reasons.push(m.error||'A manual operation is active.');
  if(!qualify.checked&&!Object.entries(m?.qualified_steps||{}).some(([key,count])=>count>=2&&Math.abs(Number(key.split(':')[1]))===choices[$('remote-speed').value]))reasons.push('This step has no qualified direction yet. Open Qualification & measured movement details to qualify it with supervision.');
  if(unknown)reasons.push('Read backend state after the lost response.');
  if(qualify.checked&&(m?.qualification_attempts>=16||m?.qualification_travel+choices[$('remote-speed').value]>3.000001))reasons.push('Qualification envelope exhausted.');
  const injected=m?.source==='synthetic_fixture'&&matching||Object.values(p?.device_telemetry?.fields||{}).some(v=>v.source==='synthetic_fixture'||v.evidence==='synthetic_fixture');
  $('remote-source').textContent=injected?'INJECTED PEER · BOUNDED MANUAL · NOT HARDWARE QUALIFICATION':enabled?'REAL HARDWARE · BOUNDED MANUAL CONTROL':'LIVE READ-ONLY · MOVEMENT DISABLED';
  $('remote-status').textContent=message||(active?m.phase==='uncertain'||m.phase==='interrupted'?'Outcome uncertain · verify and reconcile':m.phase==='stopping_axis'?'Stopping active manual axis…':'One bounded movement in progress…':matching&&m.phase==='complete'?'Movement verified by stationary position readbacks':matching&&m.phase==='blocked'?m.error:'Ready when the conditions below are met.');
  manual.hidden=!enabled;actions.hidden=true;host.querySelector('.remote-options').hidden=true;
  // Controls lead; guard explanations and receipts remain immediately below.
  const controls=host.querySelector('.remote-controls');
  // Moving even an already-positioned subtree detaches it in browsers, losing
  // pointer capture/focus on every telemetry repaint. Reorder only when needed.
  if($('remote-identity').nextElementSibling!==attendance)$('remote-identity').after(attendance);
  if(attendance.nextElementSibling!==controls)attendance.after(controls);
  if($('remote-reason').nextElementSibling!==manual)$('remote-reason').after(manual);
  if(manual.nextElementSibling!==readReal)manual.after(readReal);
  for(const b of buttons){
   const command=b.dataset.remoteCommand,direction=b.dataset.direction;
   if(command==='stop'){b.textContent='Stop axis';b.setAttribute('aria-label','Stop the active manual mount axis only');b.disabled=!enabled||!matching||!active||stopPending;continue;}
   if(command!=='nudge'){b.disabled=true;continue;}
   const map=mappings[direction];b.setAttribute('aria-label',map?`${map[0]===0?'Azimuth':'Altitude'} ${map[1]>0?'positive':'negative'} · real manual step`:'Diagonal movement not qualified for real hardware');
   const degree=choices[$('remote-speed').value]*(map?.[1]||1),key=map?`${map[0]}:${degree}`:'';
   const qualified=m?.qualification_profile_id===p?.id&&(m.qualified_steps?.[key]||0)>=2;
   b.disabled=!map||map[0]!==0||Math.abs(degree)!==.25||reasons.length>0||realPending>0||!qualify.checked&&!qualified;
   b.title=!map?'Diagonals are unqualified':map[0]===1?'Altitude movement is unqualified and disabled':Math.abs(degree)!==.25?'This increment is unqualified and disabled':!qualify.checked&&!qualified?'This direction/step needs attended qualification first':'';
  }
  boundedLabel.hidden=c.simulation;bounded.disabled=!enabled||!attended.checked||!c.hardwareFresh||!matching&&busy;host.querySelector('.cosmic-stick').setAttribute('aria-label',bounded.checked?'Bounded azimuth joystick test. One qualified pulse, up to 0.25 degrees. Release to stop. No continuous rate control.':'Analogue joystick demonstration. Live motor control unavailable. Arrow keys move the handle; release to centre.');if(bounded.checked)host.querySelector('.joystick-note').textContent='BOUNDED AZ TEST · MAX 0.25° · RELEASE TO STOP';
  $('remote-speed').disabled=busy||realPending>0;attended.disabled=busy;qualify.disabled=busy;recovery.hidden=!active||busy;recovery.disabled=realPending>0||!attended.checked;
  const report=matching?m?.last_movement:null;
  measured.textContent=report?.after?`Requested: ${report.requested_degrees}° ${report.axis===0?'azimuth':'altitude'}. Measured: ΔAz ${report.delta_azimuth_degrees.toFixed(4)}°, ΔAlt ${report.delta_altitude_degrees.toFixed(4)}°. Stop ${report.stop_accepted?'acknowledged':'unconfirmed'} · ${report.stationary_verified?'stationary verified.':'stationarity unverified.'} ${report.target_reached?'Requested displacement met.':'Requested displacement not confirmed.'}`:report?'Requested movement has no verified final displacement.':'';
  const point=c.hardwareFresh?(active&&m?.current_position?m.current_position:report?.after):null;const observedAt=point?.measured_at,age=Date.now()-Date.parse(observedAt||'');
  const property=key=>{const v=mount?.properties[key];return c.hardwareFresh&&v?.state==='supported'&&v.age_seconds<30&&typeof v.value==='number'?v.value:null;};
  const alt=point&&age>=0&&age<30000?point.altitude:property('altitude'),az=point&&age>=0&&age<30000?point.azimuth:property('azimuth');
  for(const [axis,value]of [['alt',alt],['az',az]]){const e=axes.querySelector('[data-axis-'+axis+']');e.textContent=value!==null?value.toFixed(3)+'°':'—';e.nextElementSibling.textContent=value!==null?(injected?'Synthetic fixture':'Device readback'):'Stale / unavailable';}
  $('remote-position').textContent=alt!==null&&az!==null?`Reported mount Alt ${alt.toFixed(3)}° · Az ${az.toFixed(3)}°${point&&age>=0&&age<30000?' · '+Math.floor(age/1000)+' s since readback':''} · geographic alignment unqualified`:'Current mount position stale or unavailable.';
  $('remote-position').textContent+=(Number.isFinite(nativeAge)&&nativeAge>=0&&nativeAge<30000&&pose?` · Arm ${pose.close===false?'open':pose.close===true?'stowed':'unknown'} · Tracking ${pose.tracking===false?'off':pose.tracking===true?'on':'unknown'} · native ${Math.floor(nativeAge/1000)} s old`:' · Native arm/tracking stale or unavailable');
  $('remote-reason').textContent=reasons.join(' ')||'One finite signed step. Two matching hardware readbacks qualify a direction/size. Stop axis does not abort a camera, stop tracking or Park.';
  receipt.textContent=JSON.stringify(matching?{operation_id:m.id,phase:m.phase,source:m.source,movement:report,recovery_stop:m.recovery_stop}:null,null,2);
 }
 attended.onchange=()=>paint();qualify.onchange=()=>paint();$('remote-speed').onchange=()=>paint();
 function paint(){
  const c=context(),sim=c.simulation,r=c.snapshot?.remote;last=r;prepareMode(c);
  host.dataset.manualControl=String(!sim&&!!c.manual?.manual_control);manual.hidden=sim;attendance.hidden=sim;host.querySelector('[data-real-read]').hidden=sim||!unknown;actions.hidden=!sim;host.querySelector('.remote-options').hidden=!sim;
  for(const b of buttons)if(b.dataset.remoteCommand==='nudge')b.setAttribute('aria-label','Nudge '+({N:'up (virtual altitude +)',S:'down (virtual altitude −)',E:'right (virtual azimuth +)',W:'left (virtual azimuth −)',NW:'up and left',NE:'up and right',SW:'down and left',SE:'down and right'}[b.dataset.direction])+' in simulator');
  const stopButton=buttons.find(b=>b.dataset.remoteCommand==='stop');stopButton.textContent='Stop simulator';stopButton.setAttribute('aria-label','Stop simulator');if(!sim&&!c.manual?.manual_control){stopButton.textContent='Stop axis · unavailable';stopButton.setAttribute('aria-label','Stop axis unavailable; no manual control session');}
  $('remote-source').textContent=sim?'SIMULATION ONLY · NO TELESCOPE COMMANDS':c.profile?.native_arm?.enabled?c.pointingArmed?'LIVE · ATTENDED POINTING QUALIFICATION':'LIVE · SUPERVISED NATIVE ARM CONTROL':'LIVE READ-ONLY · MOVEMENT DISABLED';
  $('remote-identity').textContent=sim?'Virtual S30 Pro control rehearsal · not a physical connection':c.profile?`${c.profile.name} · ${c.profile.model_name}`:'No selected telescope. Choose a source or camera in Configure capture.';
  const fresh=c.fresh&&r?.source==='synthetic_fixture'&&!unknown;
  const blockers=r?.blockers||[];
  $('remote-status').textContent=message||(!fresh&&sim?'Simulator state unavailable. Read it before continuing.':sim?blockers.length?'Simulator needs attention':r.parked?'Simulator stowed and stationary':r.tracking?'Simulator tracking':'Simulator deployed and stationary':(c.profile?.native_arm?.enabled?c.pointingArmed?'Native arm and attended target qualification controls are below.':'Native arm controls are available above. Other live movement remains disabled.':'Live movement requires separate physical qualification and authorization.'));
  $('remote-position').textContent=sim&&r?.altitude!==null&&r?.altitude!==undefined?`Virtual Alt/Az: ${r.altitude.toFixed(1)}° / ${r.azimuth.toFixed(1)}° · ${r.tracking?'tracking':'stationary'}`:'';
  if(sim){const valid=fresh&&r?.connected&&r?.fresh;
   for(const [axis,value]of [['alt',r?.altitude],['az',r?.azimuth]]){const e=axes.querySelector('[data-axis-'+axis+']'),known=valid&&Number.isFinite(value);e.textContent=known?value.toFixed(3)+'°':'—';e.nextElementSibling.textContent=known?'Simulated position':r?.connected===false?'Disconnected simulator':'Stale / unavailable';}
   if(!valid)$('remote-position').textContent='Virtual position stale or unavailable.';
  }
  const guidedLive=!sim&&!c.manual?.manual_control;
  liveControls.hidden=!guidedLive;pad.hidden=guidedLive;
  $('remote-speed').closest('label').hidden=guidedLive;
  if(!sim){
   const fields=c.profile?.device_telemetry?.fields||{};
   for(const [axis,member] of [['alt','altitude'],['az','azimuth']]){
    const field=fields['telescope:0/'+member],age=sampleAge(c.profile?.id+':remote:'+member,field?.received_at,field?.age_seconds);
    const available=c.hardwareFresh&&
     ['available','cached'].includes(field?.state)&&Number.isFinite(field?.value)&&
     age!==null&&age<(field.fresh_for_seconds??30);
    const e=axes.querySelector('[data-axis-'+axis+']');
    e.textContent=available?field.value.toFixed(3)+'°':'—';
    e.nextElementSibling.textContent=available?'Device readback':'Stale / unavailable';
   }
  }
  const facts=[];
  if(sim&&r)facts.push(['Connection',r.connected?'Virtual connection':'Disconnected simulator'],['Ownership',r.owned?'This simulator':'Unknown'],['State',r.fresh?'Current virtual state':'Stale'],['Arm',r.arm],['Tracking',String(r.tracking)],['Slewing',String(r.slewing)],...(r.altitude!==null?[['Virtual position',`${r.altitude.toFixed(1)}° altitude · ${r.azimuth.toFixed(1)}° azimuth`]]:[]));
  if(!sim){const d=c.profile?.hardware_capabilities?.devices.find(d=>d.device_type==='telescope'&&d.number===0);facts.push(['Connection',d?.connection_state||'Unknown'],['Ownership',d?.owned?'Backend-owned interface':'Unknown / not owned here']);for(const [key,label]of [['atpark','Logical park'],['tracking','Tracking'],['slewing','Slewing'],['altitude','Altitude'],['azimuth','Azimuth']]){const p=d?.properties[key];if(p?.state==='supported'&&typeof p.age_seconds==='number'&&p.age_seconds<30&&c.hardwareFresh)facts.push([label,String(p.value)+(key==='atpark'?' · driver state, not physical confirmation':'')]);}}
  $('remote-facts').replaceChildren(...facts.map(([label,value])=>{const row=node('div');row.append(node('dt',label),node('dd',value));return row;}));
  for(const b of buttons){const command=b.dataset.remoteCommand;if(command==='tracking'&&sim&&r)b.setAttribute('aria-pressed',String(r.tracking));else b.removeAttribute('aria-pressed');b.disabled=!sim||!fresh||pending||(command!=='stop'&&blockers.length>0)||(command==='nudge'||command==='tracking')&&r?.parked||command==='nudge'&&(r?.tracking||r?.slewing)||command==='deploy'&&!r?.parked||command==='park'&&(r?.parked||r?.tracking||r?.slewing);}
  $('remote-speed').disabled=!sim||pending;refresh.disabled=!sim||pending;$('remote-scenario').disabled=!sim||!fresh||pending;
  if(r&&document.activeElement!==$('remote-scenario'))$('remote-scenario').value=r.scenario;
  $('remote-reason').textContent=!sim?(c.profile?.native_arm?.enabled?c.pointingArmed?'Use the separate attended target qualification controls. The directional keypad below remains a simulator only.':'Only supervised native arm opening is available. Directional controls, tracking changes and motor abort remain disabled.':'Hardware controls are disabled in this backend. Stop simulator is not a physical emergency stop.'):unknown?'Outcome UNKNOWN; read state explicitly.':blockers.join(' ')||(r?.parked?'Deploy the simulator to try manual control. No real telescope is contacted.':'Each click makes one bounded virtual step. No hold-to-repeat or automatic cleanup.');
  const image=preview.querySelector('img');preview.hidden=!sim||document.body.dataset.task!=='control'||!document.getElementById('display-content').hidden;
  if(guidedLive){
   $('remote-source').textContent='TELESCOPE POSITION';
   $('remote-status').textContent=c.profile?.native_arm?.unsafe&&!c.profile.native_arm.busy?'Telescope recovery required.':'Mount position updates from the connected telescope.';
   $('remote-reason').textContent='For movement and Stop, select Wide Angle and start Live View.';
  }
  if(!sim&&c.manual?.manual_control)paintReal(c);else{manual.hidden=true;attended.disabled=false;qualify.disabled=false;}
  if(sim&&!image.getAttribute('src'))image.src='/synthetic.svg';if(!sim)image.removeAttribute('src');
 }
 return {paint};
}

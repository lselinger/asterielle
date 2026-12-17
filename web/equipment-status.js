// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Cached presentation only. Hardware requests happen only through explicit actions.
import {sampleAge} from '/sample-age.js';
const $=id=>document.getElementById(id);
function node(tag,text){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;}
export function wideCameraControls(profile,busy,send){
  const control=profile.observatory?.optional_camera,box=node('div');box.className='wide-camera-controls';
  if(!control)return box;
  const safety=profile.observatory?.safety_stop;
  if(control.owned||control.connected===false&&control.qualified){
    const button=node('button',control.pending==='session_wide_camera_connect'?'Connecting wide-angle camera…':control.pending==='session_wide_camera_disconnect'?'Disconnecting wide-angle camera…':control.owned?'Disconnect wide-angle camera':'Connect wide-angle camera');button.type='button';
    button.dataset.wideCameraAction=control.owned?'disconnect':'connect';button.disabled=busy||safety;
    button.addEventListener('click',()=>send({action:control.owned?'session_wide_camera_disconnect':'session_wide_camera_connect',id:profile.id}));box.append(button);
    box.append(node('small',control.owned?'Opened here · independent connection':'Optional telemetry · mount and telephoto camera must be connected and idle. No imaging starts.'));
  }else if(control.connected===true)box.append(node('small','Read-only observation · this camera was not opened here and will not be disconnected.'));
  else if(!control.qualified)box.append(node('small','This camera’s connection workflow is not qualified for the current driver metadata.'));
  if(safety)box.append(node('p','Requests stopped. Inspect your equipment before continuing. No automatic cleanup was attempted.'));
  else if(control.error)box.append(node('p',control.error==='wide_camera_idle_core_required'?'This connection requires both core interfaces connected, tracking off and the telephoto camera idle. No settings were changed.':control.error==='wide_camera_core_check_failed'?'Could not verify the mount and telephoto camera safely. Check their connection and the network.':control.error==='wide_camera_driver_not_qualified'||control.error==='unsupported_interface_version'?'This driver’s wide-angle connection has not been qualified. Read-only inspection remains available.':'The wide-angle connection needs a check. Existing mount and telephoto connections were left unchanged. See Source and raw diagnostics.'));
  if(profile.observatory?.error==='wide_camera_unowned_core_preserved')box.append(node('p','Close the controller that opened the wide-angle camera, then check its connection. Asterielle left every connection unchanged.'));
  return box;
}
export function describeOwnership(snapshot,elapsed=0){
  const proof=snapshot?.ownership,link=snapshot?.link;
  const remaining=proof?.seconds_remaining===null?0:Math.max(0,Math.floor((proof?.seconds_remaining||0)-elapsed));
  if(proof?.status==='confirmed_local'&&remaining>0)return {local:true,text:`Asterielle confirmed local connection intent · backend lease ${remaining}s · not exclusive`};
  if(proof?.status==='confirmed_external')return {local:false,text:'External ownership confirmed · no Asterielle control authority'};
  if(proof?.status==='unknown'||proof?.status==='confirmed_local'||['external','uncertain','local_confirmed'].includes(link?.intent))return {local:false,text:proof?.status==='confirmed_local'?'Local lease expired · ownership unknown · use read-only Check connection':link?.connected===true?'Already connected · ownership unknown · no takeover':'Ownership unknown · no blind cleanup'};
  return {local:false,text:'No local connection ownership'};
}
export function paintEquipment(profile,motion,busy,elapsed,send){
  const section=$('equipment-status');section.hidden=!profile;
  if(!profile)return;
  const equipment=profile.equipment;
  const expanded=new Set([...$('equipment-cards').children].filter(c=>c.querySelector('details')?.open).map(c=>c.dataset.key));
  const focused=document.activeElement?.dataset.equipmentAction,focusedGroup=document.activeElement?.closest('article')?.dataset.key;
  const cards=[];
  for(const group of equipment?.groups||[]){
    const card=node('article');card.className='equipment-card';card.dataset.key=`${group.device_type}:${group.number}`;
    const linkAge=group.link.age_seconds===null?null:group.link.age_seconds+elapsed;
    const observed=linkAge===null?'Not checked':linkAge>=30?'Stale · recheck':group.link.connected===true?'Connected':group.link.connected===false?'Disconnected':'Unknown';
    const phases={idle:observed,connected:observed,reading:'Reading',connecting:'Connecting',disconnecting:'Disconnecting',unknown:'Connection uncertain',safety_stop:'Stopped for inspection',failed:'Could not verify'};
    const ownership=describeOwnership(group,elapsed),mount=describeOwnership(profile.dashboard,elapsed);
    card.append(node('h3',group.name),node('p',`${group.device_type} ${group.number} · ${phases[group.link.phase]||group.link.phase} · ${ownership.text}`));
    const readings=group.telemetry.groups.find(g=>g.device_type===group.device_type&&g.number===group.number);
    const dl=node('dl'),unverified=[];dl.className='telemetry';
    const summaries={camera:['connected','camerastate','ccdtemperature','cameraxsize','cameraysize','exposuremin','exposuremax'],focuser:['connected','position','ismoving',...(profile.model_key==='s30-pro'?[]:['temperature'])],filterwheel:['connected','position','names'],switch:['connected','maxswitch','getswitchname:0','getswitch:0','getswitchvalue:0','getswitchname:1','getswitch:1','getswitchvalue:1']};
    for(const [property,reading] of Object.entries(readings?.properties||{})){
      if(!(summaries[group.device_type]||[]).includes(property))continue;
      const row=node('div'),age=reading.age_seconds===null?null:Math.floor(sampleAge(`${profile.id}/${group.device_type}:${group.number}/${property}`,reading.last_success?.received_at,reading.age_seconds)||0);
      const valid=reading.state==='available'&&age!==null&&age<30;
      const display=typeof reading.value==='boolean'?(reading.value?'Yes':'No'):property==='camerastate'?['Idle','Waiting','Exposing','Reading','Downloading','Error'][reading.value]:Array.isArray(reading.value)?reading.value.join(', '):reading.value;
      const message=valid?`${display} ${reading.unit} · ${age}s ago`:
        reading.measurement_qualification==='unverified'&&reading.state==='not_verified'?'Sensor temperature: Not yet verified':reading.state==='unsupported'?'Not supported by this interface':reading.state==='connection_required'?'Connect this interface to read':age!==null&&age>=30?'Stale · refresh required':'Not read / unavailable';
      row.append(node('dt',reading.label),node('dd',message));dl.append(row);
      if(property==='ccdtemperature'&&reading.measurement_qualification==='unverified'&&reading.last_success)unverified.push(node('p',`Driver reported ${reading.last_success.value} °C; physical measurement validity unverified · ${reading.last_success.received_at}`));
    }
    const properties=readings?.properties||{},position=properties.position,names=properties.names;
    if(group.device_type==='filterwheel'&&position?.state==='available'&&names?.state==='available'&&position.age_seconds+elapsed<30&&names.age_seconds+elapsed<30&&position.value>=0&&position.value<names.value.length)card.append(node('p',`Selected filter: ${names.value[position.value]}`));
    if(group.device_type==='camera'&&['exposuremin','exposuremax'].every(k=>['available','cached'].includes(readings?.properties?.[k]?.state)))card.append(node('p','Driver-reported limits; the entire exposure range has not been tested.'));
    card.append(dl,node('p',`Source: ${readings?.source||'not observed'} · Last successful reading: ${readings?.last_success_at||'none'}`));
    if(group.link.error){
      const reason=group.link.error==='unowned_telescope_connection'?'Telescope 0 reports connected, but ownership cannot be verified. This connection change was refused before camera properties were queried. Explicit Check / Refresh can read the camera without changing either link. No takeover or automatic disconnect was attempted.':`Reading stopped: ${group.link.error}${group.link.error_number!==null?' · ErrorNumber '+group.link.error_number:''}. No automatic cleanup or retry.`;
      card.append(node('p',reason));
    }
    const actions=node('div');actions.className='dashboard-actions';
    const optionalWide=group.device_type==='camera'&&group.number===1&&!!profile.observatory?.optional_camera;
    const targets=optionalWide&&!equipment.enabled?[['Check','reconcile'],['Refresh','refresh']]:[['Check','reconcile'],['Refresh','refresh'],['Connect interface','connect'],['Disconnect interface','disconnect']];
    for(const [label,action] of targets){
      const button=node('button',label);button.type='button';button.dataset.equipmentAction=action;
      const mutation=action==='connect'||action==='disconnect';
      button.disabled=busy||(mutation&&!equipment.enabled)||group.link.phase==='safety_stop'||
        (mutation&&profile.dashboard.link.connected===true&&!mount.local)||
        (action==='connect'&&group.link.intent!=='none')||(action==='disconnect'&&!ownership.local);
      // Even read-only checks are explicit; no rendering side effects.
      button.addEventListener('click',()=>{
        if(action==='connect'&&!window.confirm(`Experimental ${group.name} connection. Confirm separate supervised approval, idle equipment, clear surroundings, no other controller, and physical observation. Connection may initialize or home equipment; stop on unexpected behavior. No device operation setter will be sent.`))return;
        send({action:'equipment_'+action,id:profile.id,device_type:group.device_type,number:group.number});
      });actions.append(button);
    }
    card.append(actions);
    if(optionalWide)card.append(wideCameraControls(profile,busy,send));
    const details=node('details');details.open=expanded.has(card.dataset.key);details.append(node('summary','Source and raw diagnostics'),...unverified,node('pre',JSON.stringify(group,null,2)));card.append(details);cards.push(card);
  }
  $('equipment-cards').replaceChildren(...cards);
  if(focused&&focusedGroup){const card=cards.find(c=>c.dataset.key===focusedGroup);card?.querySelector(`[data-equipment-action=${focused}]`)?.focus({preventScroll:true});}
  $('equipment-experimental-note').textContent=equipment?.enabled?'Experimental interface connections enabled. Each interface requires separate supervised qualification. Check and Refresh use GET only, never connect or disconnect, and may read an already-connected camera when mount ownership is unknown.':'Check and Refresh use GET only and do not require mount ownership. Independent equipment connection changes are experimental and disabled. No battery, storage, ambient or dew-heater mapping is qualified.';
  const panel=$('motion-preparation');panel.hidden=!motion?.enabled;
  if(!motion?.enabled)return;
  const relevant=motion.profile_id===profile.id;
  $('motion-state').textContent=`${motion.phase} · API accepted: ${motion.api_accepted} · logical completion: ${motion.logical_complete} · physically observed: ${motion.physically_confirmed}${motion.error?' · '+motion.error:''}`;
  const motionFocus=document.activeElement?.closest('#motion-actions')?document.activeElement.textContent:null;
  const actions=$('motion-actions');actions.replaceChildren();
  const add=(label,disabled,fn)=>{const button=node('button',label);button.type='button';button.disabled=disabled;button.addEventListener('click',fn);actions.append(button);};
  const owned=describeOwnership(profile.dashboard,elapsed).local&&profile.dashboard.link.phase==='connected';
  for(const command of ['unpark','park'])add(command==='park'?'Prepare to Park Telescope':'Prepare to Unpark Telescope',busy||!owned||!['idle','complete','preflight_failed','reconciled'].includes(motion.phase),()=>send({action:'motion_prepare',id:profile.id,command}));
  add(motion.command==='park'?'Park Telescope':motion.command==='unpark'?'Unpark Telescope':'Confirm telescope action',busy||!relevant||motion.phase!=='prepared',()=>{
    const confirmation=window.prompt(`Physical motion requires a separately approved Stage B session. Confirm clearance, presence, idle telescope, no imaging/schedules, and no other controller. ${motion.command==='unpark'?'Unpark may deploy the arm and may change tracking.':'Park may move and stow the arm.'} AtPark does not prove physical position. Type ARM ${(motion.command||'').toUpperCase()} to send exactly one command.`);
    if(confirmation!==null)send({action:'motion_execute',id:profile.id,confirmation});
  });
  add('Confirm observed arm '+(motion.command==='park'?'stowed':'deployed'),busy||!relevant||motion.phase!=='awaiting_observer',()=>{
    if(window.confirm('Confirm you physically observed the intended arm position, stopped movement, no warnings and no unexpected behavior. API readback alone is insufficient.'))send({action:'motion_confirm',id:profile.id,observation:motion.command==='park'?'arm_stowed':'arm_deployed'});
  });
  add(motion.phase==='prepared'?'Cancel preparation':'Stop observation requests',!relevant||['idle','complete','preflight_failed','reconciled'].includes(motion.phase),()=>send({action:'motion_cancel',id:profile.id}));
  if(motionFocus)[...actions.querySelectorAll('button')].find(b=>b.textContent===motionFocus)?.focus({preventScroll:true});
  $('motion-diagnostics').textContent=JSON.stringify(motion,null,2);
}

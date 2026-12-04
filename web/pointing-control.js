// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Bounded attended qualification, using the existing backend Motion owner. */
const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
export function pointingControl({api,context,accept,onPending=()=>{}}){
 const parent=document.getElementById('remote-panel');if(!parent)return {paint(){}};
 const host=node('section');host.id='pointing-qualification';host.setAttribute('aria-label','Attended outdoor pointing qualification');
 const title=node('h3','Acquire an astronomical target'),source=node('p'),status=node('p'),coordinates=node('p'),reason=node('p'),label=node('label'),consent=node('input');
 source.className='tag';status.setAttribute('role','status');consent.type='checkbox';label.className='check-label';
 const setupText=document.createTextNode('');label.append(consent,setupText);
 const actions=node('div');actions.className='imaging-actions';
 const direct=node('button','Test direct indoor GoTo');
 const review=node('button','Check target and setup'),initialize=node('button','Initialize & centre target'),on=node('button','Enable tracking · supervised'),go=node('button','Go to Target'),abort=node('button','Stop Target Movement'),off=node('button','Stop tracking · supervised'),confirm=node('button','Expected position, stationary, no warning');
 for(const b of [review,initialize,on,go,direct,abort,off,confirm]){b.type='button';b.onkeydown=e=>{if(e.repeat&&['Enter',' '].includes(e.key))e.preventDefault();};actions.append(b);}
 const details=node('details'),receipt=node('pre');details.append(node('summary','Pointing command receipts'),receipt);
 const choose=node('a','Choose a target in Configure Capture');choose.href='#capture';
 const continueSky=node('a','Continue to native imaging');continueSky.href='/?view=stargazing&standalone=1';continueSky.hidden=true;
 reason.className='small';coordinates.className='small';host.append(title,source,status,coordinates,choose,label,actions,reason,continueSky,details);parent.querySelector('.remote-controls').before(host);
 let pending=0,unknown=false,message='',profileId=null;
 const confirmations=()=>({supervised:true,no_other_controller:true,clearance_confirmed:true,
  [context().motion?.indoor_pointing_proof?'indoor_setup_confirmed':'outdoor_setup_confirmed']:true});
 async function send(action,extra={}){
  const c=context(),p=c.profile;if(!p||!c.fresh||c.simulation)return;
  const immediate=action==='stop';if(pending&&!immediate)return;
  if(!['stop','confirm'].includes(action)&&!consent.checked)return;
  const id=p.id;pending++;onPending(true);message='Submitting one explicit qualification action…';paint();
  try{const result=await api('/api/telescopes/v1',{action:'motion_pointing_'+action,id,...(['stop','confirm'].includes(action)?{}:confirmations()),...extra});if(context().profile?.id!==id)return;unknown=false;message='';accept(result);}
  catch(e){if(context().profile?.id!==id)return;if([400,403,409].includes(e.status))message=e.message;else{unknown=true;message='Response lost. Read backend status; no command was repeated. An acknowledged abort does not prove stopped motion.';}}
  finally{pending--;onPending(pending>0);paint();}
 }
 review.onclick=()=>send('prepare',{target_id:context().target?.id});
 initialize.onclick=()=>{const c=context(),r=c.motion?.pointing_preparation;if(!r)return;
  if(window.confirm(`One native initialization toward ${c.target?.name}: firmware movement, tracking and internal plate-solving/preview images. Automatic stacking and autofocus will be disabled if enabled; those changes remain in place. The current filter and preview exposure (at most 1 s) are preserved. Internal firmware timing still needs qualification. Preview stops before the separate saved capture. Failure/Stop attempts native cancellation once; movement must be requested again after review.`))
   send('initialize',{target_id:c.target.id,review_id:r.id,confirmation:'ONE NATIVE INITIALIZATION',native_effects_confirmed:true});
 };
 const coldProof=()=>Boolean(context().motion?.independent_pointing_proof);
 on.onclick=()=>{if(window.confirm(coldProof()?'Enable tracking once from the verified cold-start setup. This may move the arm. Keep the whole path clear.':'Enable tracking once on this attended, deployed S30 Pro. This may start motor movement. Target movement and capture require separate actions.'))send('tracking',{enabled:true,confirmation:'TRACKING ON'});};
 go.onclick=()=>{const c=context(),r=c.motion?.pointing_preparation;if(!r)return;
  if(window.confirm(`Move once to ${c.target?.name}. The mount may move substantially. Stay with the telescope. No exposure, next target, retry or automatic stow follows. AbortSlew is separately available but still awaits physical qualification.`))send('execute',{target_id:c.target.id,review_id:r.id,confirmation:'ONE SUPERVISED GOTO'});
 };
 direct.onclick=()=>{
  const c=context(),r=c.motion?.pointing_preparation;
  if(r&&window.confirm('Send one bounded encoder-only GoTo. The arm may leave the cradle. Keep the full travel path clear.'))
   send('execute',{target_id:c.target.id,review_id:r.id,confirmation:'ONE DIRECT INDOOR GOTO'});
 };
 abort.onclick=()=>send('stop');
 off.onclick=()=>{if(window.confirm('Stop tracking once after fresh non-slewing readback. This does not Park, close the arm or clear an uncertain target movement.'))send('tracking',{enabled:false,confirmation:'TRACKING OFF'});};
 confirm.onclick=()=>send('confirm',{operation_id:context().motion?.operation_id,observation:'stationary_expected_position_no_warning'});
 consent.onchange=paint;
 function paint(){
  const c=context(),m=c.motion,p=c.profile;host.hidden=c.simulation||!m?.pointing_enabled;if(host.hidden)return;
  setupText.textContent=m.indoor_pointing_proof
   ?' Indoor encoder test only. The telescope is stowed, the complete arm and base travel paths are clear, and no other controller is active.'
   :coldProof()
   ?' The S30 Pro is outdoors with an initially stowed arm. The Alt/Az base is level and oriented north. The full movement path is clear and no other controller is active.'
   :' I am present outdoors. The arm is open, the Alt/Az base is level with north preparation complete, the selected sky and full movement path are clear, and no other controller or imaging operation is active.';
  if(profileId!==p?.id){profileId=p?.id;consent.checked=false;unknown=false;message='';}
  const matching=m.profile_id===p?.id,busy=m.job?.state==='running'||c.operation?.state==='running'||p?.native_arm?.busy,r=m.pointing_preparation;
  const prepared=r?.profile_id===p?.id&&r.target_id===c.target?.id&&Date.now()-Date.parse(r.created_at)<60000;
  const checked=consent.checked&&c.fresh&&!unknown&&!pending&&!busy;
  source.textContent=m.source==='synthetic_fixture'&&matching?'SYNTHETIC PEER · NOT HARDWARE QUALIFICATION':'ATTENDED QUALIFICATION · LIVE COMMANDS REQUIRE APPROVAL';
  const names={pointing_prepared:'Target reviewed. Tracking and target movement remain separate actions.',preparing:'Checking current device identity, state, location, clock and target…',executing:'One command dispatched; awaiting its acknowledgement/readback…',observing_target:'Target movement acknowledged. Checking reported position and tracking…',awaiting_pointing_confirmation:'Reported target position reached. Confirm the actual expected movement and stationary state.',complete:'Reported operation complete. No next action starts automatically.',uncertain:'Outcome needs attention. No retry or automatic cleanup was sent.',reconciled:'Motion guard reconciled; this did not qualify the previous uncertain command.',preflight_failed:'Preflight refused; no command was sent.'};
  const nativePhases={preparing_native_settings:'Preparing verified native settings…',starting_native_goto:'Starting one native target initialization…',firmware_goto:'Moving to target…',solving:'Firmware plate-solving activity reported…',stopping_internal_preview:'Stopping internal preview before saved capture…',firmware_target_ready:'Firmware target readiness reported; sky accuracy still needs verification.',cancelling_native_view:'Native cancellation requested; stopped motion is not yet verified.'};
  const nativeProgress=matching&&m.command==='native_initialization'&&m.job?.state==='running'?nativePhases[m.native_progress?.phase]:null;
  const currentStatus=nativeProgress||(matching&&m.kind==='pointing'?(names[m.phase]||m.phase):'Select a catalogue target, confirm attended setup, then check it.');
  const nativeReady=matching&&m.command==='native_initialization'&&m.phase==='awaiting_pointing_confirmation';
  const nativeUncertain=matching&&m.command==='native_initialization'&&m.phase==='uncertain';
  status.textContent=message||(!c.fresh?'Current backend state unavailable.':nativeReady?'The telescope reports the target acquired and tracking. Confirm it has finished slewing without warning, then check the short exposure for framing.':nativeUncertain?'Outcome needs attention. Review the cancellation details before trying again.':currentStatus);
  const g=matching?m.geometry:null;
  coordinates.textContent=g?`${m.target_name} · ${m.site_name} · calculated Alt ${g.altitude_degrees.toFixed(2)}°, Az ${g.azimuth_degrees.toFixed(2)}°; Sun ${g.sun_altitude_degrees.toFixed(2)}°. This calculation does not establish geographic orientation or obstruction clearance.${m.reported_separation_degrees!==undefined?' Last reported target separation '+m.reported_separation_degrees.toFixed(4)+'°; not sky-verified accuracy.':''}`:c.target?'Selected target: '+c.target.name+'. Check it before requesting movement.':'Choose a catalogue target in Configure capture first.';
  if(g&&m.height_context?.device_status==='not_implemented')coordinates.textContent+=' Device elevation unavailable (1024); calculations use the saved observatory elevation. Device height was not verified.';
  reason.textContent=m.error||'First qualification envelope: Alt/Az, target 20–80° altitude, Sun below −6°, separation at least 30°. These are test limits, not firmware travel limits. The cameras stay disconnected until target movement is verified. Abort does not send a tracking-off command; tracking state must be checked. No hold-to-repeat or automatic retry.';
  if(m.command==='native_initialization'&&!m.error)reason.textContent='Native initialization includes movement, tracking and internal imaging. Firmware readiness and reported coordinates do not independently verify sky alignment. Stop may also stop tracking; verify readbacks. No next exposure starts automatically.';
  continueSky.hidden=!(matching&&m.phase==='complete'&&m.command==='native_initialization'&&m.physically_confirmed);
  review.disabled=!checked||!c.target||m.pointing_used;
  initialize.hidden=!m.native_initialization_enabled;initialize.disabled=!checked||!prepared||m.pointing_used;
  on.disabled=!checked||!prepared||m.tracking_used?.includes('on')||m.pointing_used;
  go.disabled=!checked||!prepared||m.pointing_used;
  direct.hidden=!m.indoor_pointing_proof;direct.disabled=!checked||!prepared||m.pointing_used;
  off.disabled=!checked||!matching||m.tracking_used?.includes('off');
  abort.textContent=m.command==='native_initialization'?'Stop native initialization':'Stop Target Movement';
  const abortPhases=m.command==='native_initialization'?['preparing','executing','observing_target','awaiting_pointing_confirmation','uncertain']:['executing','observing_target','awaiting_pointing_confirmation','uncertain'];
  abort.hidden=!matching||!['target_goto','native_initialization'].includes(m.command)||!abortPhases.includes(m.phase);
  abort.disabled=!c.fresh||!!m.abort_receipt;
  confirm.hidden=!matching||m.phase!=='awaiting_pointing_confirmation';confirm.disabled=!c.fresh||busy||!!pending;
  confirm.textContent=nativeReady?'Slew finished, no warning':'Expected position, stationary, no warning';
  receipt.textContent=JSON.stringify({phase:m.phase,source:m.source,api_accepted:m.api_accepted,logical_complete:m.logical_complete,physically_confirmed:m.physically_confirmed,verification:m.verification,command_coordinates:m.command_coordinates,height_context:m.height_context,native_initialization:m.native_result,after:m.after,history:m.history,abort:m.abort_receipt,receipts:m.pointing_receipts},null,2);
 }
 return {paint};
}

// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {cameraLabel} from '/observatory-preferences.js';
import {sampleAge} from '/sample-age.js';
// Optional native arm action only. Never dispatches on paint, polling or page load.
const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
export function nativeArmControl({api,profile,simulation,accept,host:providedHost,operational=false,prepare=null,technicalHost=null}){
 const host=providedHost||document.getElementById('remote-panel');if(!host)return {paint(){}};
 let autofocus=null,autofocusLoading=false;
 function paintAutofocus(){
  if(operational)return;
  if(autofocus){autofocus.paint();return;}
  if(autofocusLoading||!profile()?.native_autofocus)return;
  autofocusLoading=true;
  import('/native-autofocus.js').then(({nativeAutofocusControl})=>{autofocus=nativeAutofocusControl({api,profile,simulation,accept});autofocus.paint();}).catch(()=>{});
 }
 const panel=node('section');panel.className='remote-native';panel.dataset.nativeArm='';panel.hidden=true;panel.setAttribute('aria-label','Telescope arm and focus');
 const heading=node('h3','Arm & focus'),status=node('p'),reason=node('p'),level=node('p'),focusStatus=node('p');focusStatus.className='small';focusStatus.dataset.nativeFocus='';focusStatus.hidden=true;status.setAttribute('role','status');reason.className=level.className='small';level.hidden=true;level.dataset.nativeLevel='';
 const read=node('button','Read arm state'),open=node('button','Open Arm'),close=node('button','Close Arm'),cancel=node('button','Stop waiting');
 open.dataset.openArm='';
 const focus=node('button','Read focus position'),minus=node('button','Focus −10'),plus=node('button','Focus +10');focus.type='button';
 minus.setAttribute('aria-label','Decrease focus position by 10 device steps');plus.setAttribute('aria-label','Increase focus position by 10 device steps');
 const controls=node('div');controls.className='remote-actions';controls.append(read,focus,minus,plus);
 const prerequisites=node('p');prerequisites.dataset.armPrerequisites='';prerequisites.className='small';
 const connections=node('a','Manage camera connections · Equipment');connections.href='/?classic=1#equipment';connections.className='button compact';
 const refreshConnections=node('button','Read mount & camera connections');refreshConnections.type='button';refreshConnections.onclick=()=>send('session_read_state');
 const cameraControls=node('div');cameraControls.className='remote-actions';
 const cameraButtons=[1,0].map(number=>{const b=node('button',`Disconnect ${cameraLabel(number)}`);b.type='button';b.dataset.armCameraDisconnect=String(number);b.onclick=()=>{if(!b.disabled&&window.confirm(`Disconnect ${cameraLabel(number)} only? Fresh idle and ownership checks must pass; the mount connection is retained.`))send(number===0?'session_camera_disconnect':'session_wide_camera_disconnect');};cameraControls.append(b);return b;});
 const recover=node('button','Recover idle connections');recover.type='button';recover.dataset.idleConnectionRecovery='';
 const recoveryHelp=node('p');recoveryHelp.className='small';recoveryHelp.setAttribute('role','status');
 recover.onclick=()=>{if(!recover.disabled)send('session_recover_idle',{supervised:true,no_other_controller:true});};
 const label=node('label'),supervised=node('input');supervised.type='checkbox';
 label.append(supervised,document.createTextNode(operational?' I’m beside the telescope and it is clear to operate.':' Manual recovery/focus authorization: attended, path clear, no other app controlling the telescope.'));
 const physical=node('div');physical.className='remote-actions';
 const deployed=node('button','Arm open, stationary, no warning'),stowed=node('button','Still stowed, stationary, no warning');physical.append(deployed,stowed);
 const reconcile=node('button','Confirm current pose is stationary, no warning');
 const visual=node('button','Record visual check · stationary, no warning');visual.type='button';
 const armIntent=node('p','Keep the arm’s path clear before opening or closing.');armIntent.className='small';
 const armActions=node('div');armActions.className='remote-actions';armActions.append(open,close,cancel);
 const diagnosticOpen=node('button','Diagnostic Open · prerequisites already satisfied'),diagnosticClose=node('button','Diagnostic Close · prerequisites already satisfied');
 const details=node('details'),summary=node('summary','Technical diagnostics');
 details.append(summary,reason,level,prerequisites,connections,refreshConnections,cameraControls,visual,diagnosticOpen,diagnosticClose,node('p','Optional authenticated native arm operation using this computer’s configured local signing credential and Asterielle’s own protocol implementation. Native focus adjustments use one absolute request and fresh position verification. Signed step direction is shown; inward/outward optical direction remains unqualified. Alpaca remains the acquisition backend. No MoveAxis, GoTo, tracking, imaging or automatic retry is included. Stop waiting closes the reader; it does not stop motors.'));
 const manual=node('details');
 if(operational){
  manual.append(node('summary','Manual focus'),focusStatus,node('p','Adjusting focus here stops Live View. Start it again to check the result.'),label,controls);
  details.append(read,focus);
 }
 panel.id='arm-and-focus';
 panel.append(heading,status,armActions,armIntent,recoveryHelp,recover,...(operational?[manual]:[focusStatus,label,controls]),physical,reconcile,details);if(host.dataset.manualControl==='true')host.querySelector('.remote-controls').after(panel);else host.querySelector('.remote-controls').before(panel);
 if(technicalHost){summary.textContent='Arm & manual focus';technicalHost.append(details);}
 for(const b of [read,focus,minus,plus,open,close,cancel,deployed,stowed,reconcile]){b.type='button';b.disabled=true;b.onkeydown=e=>{if(e.repeat&&['Enter',' '].includes(e.key))e.preventDefault();};}
 let pending=false,uncertain=false,message='';
 function state(){return profile()?.native_arm;}
 async function send(action,extra={}){
  const p=profile(),s=state();if(pending||!p)return;
  pending=true;message='';paint();
  try{if(prepare&&['session_arm_open','session_arm_close','native_arm_focus_read','native_arm_focus_minus','native_arm_focus_plus'].includes(action))await prepare(p.id);const data=await api('/api/telescopes/v1',{action,id:p.id,...extra});accept(data);uncertain=false;}
  catch(e){if([400,403,409].includes(e.status))message=e.message;else{uncertain=true;message='Request outcome unknown. Check operation status; no command was retried.';}}
  finally{pending=false;paint();}
 }
 read.onclick=async()=>{
  if(uncertain){pending=true;paint();try{accept(await api('/api/telescopes/v1'));uncertain=false;message='Backend state read. No movement command repeated.';}catch{message='Backend state is unavailable; no command repeated.';}finally{pending=false;paint();}}
  else send('native_arm_inspect');
 };
 open.onclick=()=>{if(!open.disabled&&!uncertain)send('session_arm_open',{supervised:true,no_other_controller:true});};
 diagnosticOpen.onclick=()=>{if(supervised.checked&&!uncertain)send('native_arm_open',{supervised:true,no_other_controller:true,confirmation:'OPEN ARM'});};
 close.onclick=()=>{if(!close.disabled&&!uncertain)send('session_arm_close',{supervised:true,no_other_controller:true});};
 diagnosticClose.onclick=()=>{if(supervised.checked&&!uncertain)send('native_arm_close',{supervised:true,no_other_controller:true,confirmation:'CLOSE ARM'});};
 focus.onclick=()=>send('native_arm_focus_read');
 for(const [button,action] of [[minus,'native_arm_focus_minus'],[plus,'native_arm_focus_plus']])button.onclick=()=>{if(supervised.checked&&!uncertain)send(action,{supervised:true,no_other_controller:true});};
 cancel.onclick=()=>{const job=profile()?.observatory?.job;if(job?.state==='running'&&['session_arm_open','session_arm_close'].includes(job.action))send('session_stop');else send('native_arm_cancel',{operation_id:state()?.operation_id});};
 deployed.onclick=()=>send('native_arm_confirm',{operation_id:state()?.operation_id,observation:'deployed_stationary_no_warning'});
 stowed.onclick=()=>send('native_arm_confirm',{operation_id:state()?.operation_id,observation:'stowed_stationary_no_warning'});
 reconcile.onclick=()=>send('native_arm_reconcile',{operation_id:state()?.operation_id,
  observation:state()?.reported_pose_recovery===true?'reported_stowed_stationary':state()?.focus_recovery===true?'focus_stationary':state()?.native_state?.close?'stowed_stationary_no_warning':'deployed_stationary_no_warning'});
 visual.onclick=()=>{const receipt=state()?.command_receipt;if(receipt)send('native_arm_visual_confirm',{operation_id:receipt.operation_id,observation:receipt.result.final_native_state.close?'stowed_stationary_no_warning':'deployed_stationary_no_warning'});};
 supervised.onchange=paint;
 function paint(){
  const p=profile(),s=state();panel.hidden=simulation()||!p;
  const job=p?.observatory?.job,armJob=job&&['session_arm_open','session_arm_close'].includes(job.action),preparing=armJob&&job.state==='running';
  const busy=preparing||s?.busy||['preparing','executing','awaiting_physical'].includes(s?.phase);
  const age=s?.observed_at?(Date.now()-Date.parse(s.observed_at))/1000:Infinity;
  const fresh=Number.isFinite(age)&&age>=0&&age<30,n=s?.native_state;
  const closing=s?.operation==='close-altaz';
  const groups=p?.inspection?.groups||[];
  const reading=(kind,number,member)=>{
   const r=groups.find(g=>g.device_type===kind&&g.number===number)?.properties?.[member];
   const age=sampleAge(p?.id+':arm:'+kind+number+member,r?.last_success?.received_at,r?.age_seconds);
   return ['available','cached'].includes(r?.state)&&age!==null&&age<(r.fresh_for_seconds??30)?r.value:undefined;
  };
  const camera=n=>{const c=reading('camera',n,'connected');return c===false?`${cameraLabel(n)}: disconnected`:c===true?`${cameraLabel(n)}: connected — disconnect explicitly in Equipment (idle is still connected)`:`${cameraLabel(n)}: stale / unknown — read connections`;};
  const mount=reading('telescope',0,'connected'),tracking=reading('telescope',0,'tracking'),slewing=reading('telescope',0,'slewing');
  prerequisites.textContent='Arm prerequisites · '+[mount===true?'Mount connected':mount===false?'Mount disconnected':'Mount connection stale / unknown',tracking===false?'tracking off':tracking===true?'tracking ON — stop tracking':'tracking stale / unknown',slewing===false?'not slewing':slewing===true?'SLEWING — stop slew':'slewing stale / unknown',camera(0),camera(1)].join(' · ');
  refreshConnections.disabled=pending||busy||s?.unsafe;
  for(const b of cameraButtons){const number=Number(b.dataset.armCameraDisconnect),owned=p?.observatory?.owned_interfaces?.includes('camera:'+number),connected=reading('camera',number,'connected');
   const allowed=number===0?p?.observatory?.telephoto_disconnect_enabled:p?.observatory?.optional_camera?.owned;
   b.disabled=pending||busy||s?.unsafe||p?.observatory?.safety_stop||!allowed||!owned||number===0&&!p?.observatory?.owned_interfaces?.includes('telescope:0')||connected!==true;
   b.title=connected===false?'Already disconnected':connected===undefined?'Read fresh connection state first':!owned?'No current local ownership. Use explicit idle connection recovery below; a fresh read does not grant authority':'Fresh idle and ownership checks run before any setter';
  }
  if(reading('camera',1,'connected')===true)prerequisites.textContent+=' · Disconnect Wide Angle before Telephoto; its existing cleanup checks require the core camera connected and idle.';

  const recovery=p?.observatory?.idle_connection_recovery,unownedCamera=reading('camera',0,'connected')===true&&!p?.observatory?.owned_interfaces?.includes('camera:0');
  recover.hidden=!recovery?.available;recover.disabled=pending||busy||s?.unsafe||!supervised.checked||p?.observatory?.job?.state==='running';
  const report=recovery?.report;
  const recoveryErrors={mount_tracking_active:'Mount tracking is on. Stop tracking through its own controls and read state.',mount_slewing_active:'Mount reports slewing. Stop the slew through its own controls and read state.',native_pose_stale:'Native arm pose is stale or missing. Click Read arm state, confirm stowed Alt/Az and tracking off, then retry recovery.',native_stow_unverified:'Fresh qualified native status must confirm arm stowed, Alt/Az and tracking off. Read arm state; do not infer pose from Alpaca AtPark.',camera_not_idle:'A camera is not Idle. Finish or abort its exposure through its camera controls, then read state.',mount_not_idle_parked:'The mount must be stationary, tracking off and parked/stowed. Read state and resolve its active operation first.',get_rejected:'A required status read was rejected; no release is permitted without fresh usable state.',TimeoutError:'A required read timed out; check connectivity and refresh state.',interface_or_driver_unqualified:'The interface or driver identity is not qualified for this recovery.',marker_identity_mismatch:'A connection record belongs to a different device; resolve it in Equipment before recovery.',connection_changed_before_release:'A connection changed during verification; stop and check for another controller.'};
  recoveryHelp.textContent=report?.outcome==='complete'?'Idle connections released and verified; mount reconnected with new local ownership. Cameras are disconnected. Read arm state before Open.':report?`Idle connection recovery ${report.outcome}: ${String(recoveryErrors[report.error]||report.error||'see receipt').replace(/\.+$/,'')}. No automatic retry. Inspect Equipment recovery before continuing.`:unownedCamera?'Camera 0 is connected read-only, but has no current local owner. Refresh cannot grant authority. With the existing attendance/no-other-controller authorization, Recover idle connections releases Camera 1, Camera 0 and mount connections, then reconnects the mount only. Fresh parked/idle checks are mandatory; no arm movement or exposure.':'';
  const phase={reconciled_by_telemetry:`Arm ${n?.close?'closed':'open'} · stationary pose verified by telescope readback`,telemetry_verified:'Arm pose verified by completion event and native readback; no visual confirmation claimed.',focus_verified:'Focus adjustment verified by position readback.',preparing:'Checking identity and idle state…',executing:'Native arm operation in progress…',awaiting_physical:'Verify the physical arm pose.',complete:closing?'Arm closing physically confirmed.':'Arm opening physically confirmed.',no_deployment:'No physical deployment confirmed.',uncertain:operational&&fresh&&n&&!s?.reported_pose_recovery?
   `Telescope reports the arm ${n.close?'closed':'open'}. Confirm it is stationary and shows no warning.`:
   fresh&&n?.close&&s?.reported_pose_recovery?'Recovery required. Arm reports stowed. Verify idle and recover before using the arm.':'Recovery required. Check arm for recovery to get a fresh reading.',blocked:'Last arm attempt was blocked. Current prerequisites are below.'}[s?.phase];
  const jobFeedback=armJob&&(preparing||!s?.observed_at||Date.parse(s.observed_at)<=Date.parse(job.finished_at||job.started_at))?(job.error||job.stage):null;
  status.textContent=message||jobFeedback||phase||(fresh&&n?`Arm reported ${n.close?'stowed':'open'} · ${n.tracking?'tracking reported':'not tracking'} · ${n.equ_mode?'EQ':'Alt/Az'} mode · ${Math.floor(age)}s old`:'Read the real arm state before opening.');
  if(s?.unsafe&&!busy&&s?.recovery_pose==='out_of_position')
   status.textContent='The arm stopped before reaching its open position. Keep its path clear. Stow it with the telescope controls, then check the arm again.';
  else if(s?.unsafe&&jobFeedback==='arm_open_move_failed')
   status.textContent='The telescope reported that the arm did not finish moving. Check the arm for recovery.';
  if(operational&&!message&&!busy&&!s?.unsafe)status.textContent=!s?.enabled?'Arm controls are unavailable for this telescope.':fresh&&n?(n.close?'Arm closed':'Arm open'):'';
  if(operational){
   recoveryHelp.hidden=!s?.unsafe;
   const recoveryHost=s?.unsafe?panel:details;
   if(recover.parentElement!==recoveryHost){if(recoveryHost===panel)recoveryHelp.after(recover);else details.append(recover);}
  }
  const balance=s?.result?.attitude?.balance_sensor;
  const values=balance?.source_path==='balance_sensor.data'?balance.values:null;
  const fields=['x','y','angle'].filter(k=>typeof values?.[k]==='number'&&Number.isFinite(values[k]));
  level.hidden=!fields.length;
  level.textContent=fields.length?`${fresh?'Level sensor':'Last level sensor · stale'}: ${fields.map(k=>`${k.toUpperCase()} ${Number(values[k].toPrecision(6))}`).join(' · ')}. Raw device values; units, axis orientation and calibration unqualified.`:'';
  reason.textContent=(s?.error?(s.phase==='blocked'?'Previous attempt result: ':'')+s.error:null)||s?.disabled_reason||(fresh?'Source: authenticated telescope status. Physical confirmation remains separate.':n?'Previous arm reading is stale.':'No native arm state has been read.');
  const faults=[...(s?.command_receipt?.result?.verification?.tracking_faults||[]),...(s?.result?.tracking_faults||[])];
  if(faults?.length)reason.textContent+=` Tracking fault retained (code ${faults.map(f=>f.code).join(', ')}). Tracking readiness is not verified.`;
  visual.hidden=!s?.visual_confirmation_pending;visual.disabled=pending||busy||s?.unsafe;
  if(s?.command_receipt?.visual_observation)reason.textContent+=' Visual observation recorded separately for the last arm command.';
  if(operational){
   manual.hidden=!s?.focus_move_enabled;
   const readHost=s?.unsafe||uncertain?panel:details;
   if(read.parentElement!==readHost){if(readHost===panel)reconcile.before(read);else details.append(read);}
  }
  read.hidden=operational&&!uncertain;
  read.textContent=uncertain?'Check operation status':s?.unsafe?'Check arm for recovery':'Read arm state';
  read.disabled=pending||!s?.status_read_enabled||busy;open.disabled=pending||uncertain||busy||!s?.enabled||s?.unsafe||operational&&fresh&&n?.close===false;
  diagnosticOpen.disabled=open.disabled||!s?.qualified_firmware||!fresh||n?.close!==true||!supervised.checked;diagnosticOpen.type=diagnosticClose.type='button';
  close.disabled=pending||uncertain||busy||!s?.enabled||s?.unsafe||operational&&fresh&&n?.close===true;
  diagnosticClose.disabled=close.disabled||!s?.qualified_firmware||!fresh||n?.close!==false||n?.tracking!==false||n?.equ_mode!==false||!supervised.checked;
  focus.disabled=pending||uncertain||busy||!s?.enabled;
  focus.hidden=!s?.focus_read_enabled||operational;
  const primary=s?.result?.focus_position,secondary=s?.result?.autofocus_device?.reported_focusers?.second_focuser;
  const focusFacts=[];
  if(Number.isInteger(primary))focusFacts.push(`Primary focus position ${primary} device steps`);
  if(Number.isInteger(secondary?.position))focusFacts.push(`Secondary focuser position ${secondary.position} device steps`);
  else if(Number.isInteger(secondary?.step))focusFacts.push(`Secondary focuser reported step ${secondary.step}`);
  if(['idle','moving','working'].includes(secondary?.state))focusFacts.push(`Secondary focuser reported ${secondary.state}`);
  focusStatus.hidden=!focusFacts.length||operational&&!fresh;
  focusStatus.textContent=focusFacts.length?`${fresh?'':'Last reading · stale · '}${focusFacts.join(' · ')}`:'';

  for(const b of [minus,plus]){b.hidden=!s?.focus_move_enabled;b.disabled=pending||uncertain||busy||!s?.enabled||s?.unsafe||!supervised.checked;}
  label.hidden=!s?.enabled||busy||operational&&!s?.focus_move_enabled&&!recovery?.available;supervised.disabled=pending||busy;
  cancel.hidden=!busy;cancel.disabled=pending;cancel.textContent=preparing?(s?.busy&&['open','close-altaz'].includes(s.operation)?'Stop waiting · not motor Stop':'Cancel preparation'):'Stop waiting';cancel.title='Cancels pending preparation or closes the native reader; does not stop physical motors after dispatch.';
  physical.hidden=s?.phase!=='awaiting_physical';deployed.disabled=stowed.disabled=pending;
  deployed.hidden=closing;stowed.textContent=closing?'Arm stowed, stationary, no warning':'Still stowed, stationary, no warning';
  reconcile.textContent=s?.reported_pose_recovery?'Verify idle and recover arm controls':'Confirm current pose is stationary, no warning';
  reconcile.hidden=s?.phase!=='uncertain'||busy||!fresh||!n||s?.recovery_pose==='out_of_position';reconcile.disabled=pending;
 }
 return {paint(){paint();paintAutofocus();}};
}

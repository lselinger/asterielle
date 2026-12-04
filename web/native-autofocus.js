// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Explicit native AF only; never dispatches on rendering, navigation or capture.
const node=(tag,text)=>{const n=document.createElement(tag);if(text)n.textContent=text;return n;};
export function nativeAutofocusControl({api,profile,simulation,accept}){
 const host=document.getElementById('remote-panel');if(!host)return {paint(){}};
 const panel=node('section');panel.className='remote-native native-autofocus';panel.setAttribute('aria-label','Native Camera 0 autofocus');
 const heading=node('h3','Telephoto autofocus'),status=node('p'),hint=node('p');status.setAttribute('role','status');hint.className='small';
 const prior=node('p');prior.className='small';prior.setAttribute('aria-label','Last autofocus attempt');prior.hidden=true;
 const start=node('button','Autofocus Telephoto'),cancel=node('button','Cancel autofocus'),check=node('button','Check AF state · no changes');
 const recover=node('button','Stop retained preview');
 const actions=node('div');actions.className='remote-actions';actions.append(start,cancel,check,recover);
 const detail=node('details'),receipt=node('pre');detail.append(node('summary','Autofocus evidence'),receipt);
 panel.append(heading,status,hint,prior,actions,detail);host.append(panel);
 let pending=false,unknown=false,message='';
 async function send(action,fields={}){
  const p=profile();if(!p||pending)return;pending=true;message='';paint();
  try{accept(await api('/api/telescopes/v1',{action,id:p.id,...fields}));unknown=false;}
  catch(e){message=e.message||'Response unavailable. Refresh backend state; no autofocus retry was sent.';if(![400,403,409].includes(e.status))unknown=true;}
  finally{pending=false;paint();}
 }
 for(const b of [start,cancel,check,recover]){b.type='button';b.onkeydown=e=>{if(e.repeat&&['Enter',' '].includes(e.key))e.preventDefault();};}
 start.onclick=()=>{
  if(!start.disabled&&window.confirm('Run one attended Telephoto autofocus attempt? The telescope must be open, stationary in Alt/Az, tracking off, with no other controller. This qualification attempt sends autofocus directly without starting scenery or changing camera selection. Firmware may take working exposures and move the focuser. Their count/durations, preview-free support and terrestrial AF success are unqualified; firmware may require an active view and reject this attempt. No mount movement, saved photograph or automatic retry.'))send('native_autofocus_start',{supervised:true,no_other_controller:true});
 };
 cancel.onclick=()=>send('native_autofocus_cancel',{operation_id:profile()?.native_autofocus?.operation_id});
 recover.onclick=()=>{if(!recover.disabled&&window.confirm('Stop this controller’s retained Camera 0 scenery preview and any associated AF? Confirm attendance and no other controller. This does not stop mount motors or another exposure, and never starts AF again.'))send('native_autofocus_stop_preview',{operation_id:profile()?.native_autofocus?.operation_id,supervised:true,no_other_controller:true});};
 check.onclick=async()=>{
  if(unknown){pending=true;paint();try{accept(await api('/api/telescopes/v1'));unknown=false;message='Backend refreshed. Check AF state explicitly; no retry.';}catch{message='Backend unavailable; no command repeated.';}finally{pending=false;paint();}}
  else send('native_autofocus_check');
 };
 function paint(){
  const p=profile(),s=p?.native_autofocus,r=s?.result;panel.hidden=simulation()||!s;if(panel.hidden)return;
  const busy=s.busy;
  const directReady=s.preparation==='direct_camera0';
  const phases={checking:'Checking camera, preview and mount…',starting_preview:'Starting scenery working preview…',starting_autofocus:'Requesting native autofocus…',focusing:'Firmware autofocus running…',stopping_autofocus:'Requesting autofocus stop…',stopping_preview:'Stopping our working preview…'};
  const outcomes={complete:'Firmware reports autofocus complete · final position and idle camera verified. Optical sharpness still needs visual review.',failed:'Firmware reports autofocus failed. No capture or automatic retry.',cancelled:'Autofocus cancelled; camera idle and stationary focus verified.',uncertain:'Autofocus outcome uncertain. Further device operations are guarded; check state. No retry.',observed:'Camera idle and focus position stable. This does not prove optical focus.',blocked:'Autofocus preparation blocked; see the reason below.'};
  status.textContent=message||(busy?phases[s.progress]||'Preparing native autofocus…':outcomes[s.phase]||'Native autofocus qualification pending.');
  if(!message&&!busy&&s.phase==='uncertain'&&r?.autofocus_requests===0&&r.preview_requests===1)status.textContent='Autofocus not started · scenery preparation stopped. Further device operations are guarded; check state. No retry.';
  if(!busy&&Number.isInteger(r?.initial_position)&&Number.isInteger(r?.focus_position))status.textContent+=` Focus ${r.initial_position} → ${r.focus_position} device steps${s.observed_at?' · '+s.observed_at:''}.`;
  if(r?.failed_method)status.textContent+=` Response stage: ${r.failed_method}.`;
  if(!busy&&Number.isInteger(r?.error_code)&&r.error_code!==0)status.textContent+=` Firmware code ${r.error_code}.`;
  const reasons={_Rejected:'The native settings reply failed strict parsing before preview or autofocus. No AF was sent; a parser diagnostic update is pending activation.',autofocus_settings_ambiguous_duplicate:'Native settings contain ambiguous duplicate fields. Camera selection and automatic-AF settings must be unique; no preview or AF was sent.',autofocus_parse_invalid_number:'A native response contains an invalid numeric value. No unsafe defaults were substituted.',autofocus_camera0_selection_required:'Native camera selection is not verified as Camera 0. No AF started; camera selection must be resolved before this test.',autofocus_automatic_af_setting_unknown:'The native after-GoTo AF option could not be read as a Boolean. No setting was changed.',autofocus_view_not_idle:'A native preview is active or unknown. Finish it through its owning controller before starting AF.',autofocus_camera_not_idle:'The native camera is busy or its state is unknown. Finish the active operation first.',autofocus_competing_activity:'A native plan or another imaging activity is active or unknown. Finish that activity first.',autofocus_completion_timeout:'No verified autofocus completion arrived before the time limit. No AF retry or photograph was sent; inspect the receipt and current state.',autofocus_preview_camera_or_mode_unverified:'The new preview did not confirm Camera 0 scenery mode. No AF command was sent; inspect cleanup evidence.',autofocus_cleanup_unverified:'Preview shutdown or camera idle could not be verified. Further operations remain guarded.'};
  reasons.autofocus_focuser_not_idle='The native focuser is moving or its idle state is unknown. No AF was sent.';
  reasons.autofocus_direct_idle_unverified='Autofocus ended without verified idle camera and stationary focuser. Further operations remain guarded; check current state.';
  reasons.autofocus_rpc_rejected='The firmware rejected the command; see its code and response stage. No fallback preview or second autofocus request was sent.';
  reasons.autofocus_tracking_fault=r?.autofocus_requests===0?'The native scenery workflow reported a tracking-status fault while reporting tracking off. Preparation stopped; this is not an autofocus failure or proof that tracking started. Check current state; no automatic retry.':'The native scenery workflow reported a tracking-status fault while reporting tracking off. Autofocus was requested, but its outcome remains uncertain. Review Stop evidence and check current state; no automatic retry.';
  reasons.autofocus_tracking_not_off='Tracking status during scenery preparation was active, invalid or failed validation. Preparation stopped. Check current device state before any further operation.';
  reasons.autofocus_preview_not_ready='Scenery did not confirm camera/stage readiness within the bounded check. Autofocus was not started; review preview shutdown and current state.';
  reasons.autofocus_preview_stage_failed='Scenery returned an invalid or failed preview-stage readback. Autofocus was not started; review preview shutdown and current state.';
  if(r?.source==='synthetic_fixture')status.textContent='SYNTHETIC PEER · '+status.textContent;
  hint.textContent=reasons[s.error]||s.error||(s.phase==='complete'?'Telephoto autofocus. No saved photograph was requested. Review optical sharpness in a separately authorized capture.':!s.enabled?'Attended native controls are not armed in this backend.':!s.owned?'Connect mount and Camera 0 here. Existing read-only connections cannot grant control.':'Open arm · stationary Alt/Az · tracking off · both cameras idle or disconnected. Camera 0 must be selected in native settings, no active preview/plan. No scenery startup or camera-selection change is requested. Preview-free operation is awaiting hardware qualification. After-GoTo AF preferences are preserved. The server verifies fresh state. Internal exposures are firmware-managed; no photograph is taken by this button.');
  if(r?.error_code===279&&!busy)hint.textContent='Firmware reports no star detected (279). An idle camera or unsuitable scene may prevent autofocus. This does not establish which cause applies; no preview or retry was started.';
  const last=s.command_receipt?.result,fault=last?.tracking_faults?.find(f=>f.event==='ScopeTrack'&&f.state==='off'&&f.tracking===false&&Number.isInteger(f.code));
  prior.hidden=!fault;
  prior.textContent=fault?`Last attempt: tracking-status fault ${fault.code}, reported off. ${last.autofocus_requests===0?'No autofocus command was sent. ':'Autofocus was requested; inspect its separate completion evidence. '}${last.preview_stop_acknowledged===true?'Working-preview Stop acknowledged. ':'Working-preview Stop not verified. '}${last.camera_idle_verified===true?'Camera idle readback verified. ':'Camera idle not verified. '}The original uncertain receipt is retained; an idle check does not turn it into success.`:'';
  if(s.start_enabled===false&&!busy){
   const reason='Use Telephoto → Auto Focus in Workbench Live View. Starting focus without Live View can enable tracking. Use Check AF state for recovery.';
   hint.textContent=s.error?hint.textContent+' '+reason:reason;
  }else if(!directReady&&!busy)hint.textContent='The autofocus update requires backend activation.';
  start.disabled=pending||unknown||busy||s.unsafe||!s.enabled||!s.owned||!directReady||s.start_enabled!==true;
  cancel.hidden=!busy;cancel.disabled=pending||!busy;
  check.disabled=pending||busy||!s.enabled;
  recover.hidden=busy||!s.unsafe||s.command_receipt?.result?.preview_requests!==1;recover.disabled=pending||busy||!s.enabled||!s.owned;
  receipt.textContent=JSON.stringify(s.command_receipt||r||{},null,2);
 }
 return {paint};
}

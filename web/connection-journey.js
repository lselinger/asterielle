// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
const $=id=>document.getElementById(id),put=(id,value)=>{if($(id).textContent!==value)$(id).textContent=value;};
let signature='',choice=null,recoveryStep='';
export function paintJourney(data,profile,busy,live=true){
 const journey=data?.connection_journey||{},guided=profile?.observatory?.guided||{},owns=profile?.observatory?.owned_interfaces?.length>0;
 const step=`${profile?.id||''}/${guided.phase||''}`;
 if(step!==recoveryStep){recoveryStep=step;$('journey-restarted').checked=false;}
 const candidates=journey.candidates||[],next=JSON.stringify(candidates.map(c=>[c.candidate_id,c.name]));
 if(signature!==next){signature=next;choice=candidates.length===1?candidates[0].candidate_id:null;
  $('journey-device').replaceChildren(new Option('Choose your telescope',''),...candidates.map(c=>new Option(`${c.name} · ${c.ip}:${c.port}`,c.candidate_id)));
 }
 $('journey-device').value=choice||'';
 $('journey-observe').hidden=!live||!['found','choose'].includes(journey.state)||!choice||owns;$('journey-observe').disabled=busy;
 $('journey-verify').disabled=busy;for(const field of ['journey-ip','journey-port'])$(field).disabled=busy;
 $('journey-choice').hidden=journey.state!=='choose';$('journey-device').disabled=busy;
 $('journey-help').hidden=!['not_found','failed'].includes(journey.state)&&guided.phase!=='unavailable';
 $('journey-restart').hidden=guided.phase!=='restart';
 const searching=['searching','cancelling'].includes(journey.state);
 document.querySelector('.profile-choice').hidden=!profile;
 if(live&&!profile){
  put('session-state',searching?'Searching for your telescope…':candidates.length===1?`${candidates[0].name} found`:'Let’s find your telescope');
  put('session-hint',candidates.length?'Connect to remember your telescope and prepare its camera.':'Power on your Seestar, then select Find my telescope.');
  $('connection-banner').hidden=true;
  if(candidates.length){put('next-action','Your telescope is found. Connect when you’re ready, or choose tonight’s targets in Night Planner.');put('preview-reason','No image yet. Connect your telescope, or explore tonight’s sky in Night Planner.');}
 }
 $('journey-panel').hidden=!live||(!searching&&!['found','choose','not_found','failed'].includes(journey.state)&&!['verifying','checking','connecting','connecting_camera','restart','unavailable'].includes(guided.phase));
 $('journey-progress').hidden=!searching&&profile?.observatory?.job?.state!=='running';
 put('journey-message',journey.state==='found'?`${candidates[0].name} · ${candidates[0].ip}:${candidates[0].port} · ${candidates[0].interfaces.length} advertised equipment interfaces verified. Select Connect to continue.`:searching||['not_found','failed'].includes(journey.state)?journey.message:guided.message||journey.message||'');
 let action=null,label=null;
 if(searching){action='cancel_observatory_search';label='Cancel search';}
 else if(!owns&&guided.phase==='controller'){action='continue_observatory';label='Continue connecting';}
 else if(!owns&&guided.phase==='restart'){action='reconnect_after_restart';label='Reconnect after restart';}
 else if(!owns&&guided.phase==='assistance'){action='open_connection_diagnostics';label='View connection help';}
 else if(!owns&&guided.phase==='unavailable'){action='connect_observatory';label='Try again';}
 else if(!owns&&['found','choose'].includes(journey.state)){action=choice?'connect_discovered':'choose_telescope';label=choice?'Connect':'Choose your telescope';}
 else if(!profile||journey.state==='not_found'||journey.state==='failed'){action='find_observatory';label='Find my telescope';}
 if(action&&!profile?.observatory?.safety_stop){$('session-toggle').dataset.action=action;put('session-toggle',label);$('session-toggle').disabled=busy&&!searching;}
 $('simulator-connection-action').textContent=(data?.devices||[]).some(d=>d.source==='alpaca')?'Connect my telescope':'Find my telescope';
 $('simulator-connection-action').disabled=!data||busy;
 if(guided.phase==='controller'){
  put('session-state','Connection already open');put('session-hint','Finish the previous session to connect here.');
  $('connection-recovery').hidden=false;put('recovery-title','Finish the previous connection');
  put('recovery-summary','A connection is already open. Finish imaging or schedules in the application that opened it, then disconnect there. Asterielle has not taken over that connection.');
  put('recovery-next','Close other controllers or the previous Asterielle session, then select Continue connecting.');
 }else if(guided.phase==='restart'){
  put('session-state','The connection is still open');put('session-hint','Follow the restart guidance below.');
  $('connection-recovery').hidden=false;put('recovery-title','The connection is still open');
  put('recovery-summary','If the previous session cannot be found, a supervised restart may be needed to close its retained connection. Asterielle cannot restart the telescope.');
  put('recovery-next','Follow the steps below, confirm that you have restarted safely, then select Reconnect after restart.');
 }else if(guided.phase==='assistance'){
  if(!owns){put('session-state','Connection help');put('session-hint','Review the next supervised step in Diagnostics.');}
  $('connection-recovery').hidden=false;put('recovery-title','Let’s review the connection');
  put('recovery-next','Guided recovery has stopped. Open the connection help for exact results and the next supervised step. No forced disconnect or takeover was attempted.');
 }
 if(profile&&!owns&&action===null&&!profile.observatory?.safety_stop){$('session-toggle').dataset.action='connect_observatory';put('session-toggle','Connect');$('session-toggle').disabled=busy;}
 if(profile?.observatory?.job?.state==='running'&&profile.observatory.job.stage)put('session-state',profile.observatory.job.stage);
}
export function selectedCandidate(){return choice;}
export function chooseCandidate(){choice=$('journey-device').value||null;}

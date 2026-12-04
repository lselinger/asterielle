// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Display cache only. No device or acquisition API is used by this component.
export function installScientificDisplay(){
 const $=id=>document.getElementById(id),base='/api/imaging/display/v1';
 let source=null,generation=0,timer=null,uploading=false,controller=null,session=null,pendingSession=null,lastAttempt='';
 const sessionKey=s=>s?.product?`${s.session_id}/${s.product}`:'';
 function sessionStatus(){
  const stage=session?.error?'Needs attention':['running','processing','pause_pending'].includes(session?.state)?'Building stack':session?.state?.replaceAll('_',' ');
  $('display-session-status').textContent=!$('display-follow').checked?'Automatic following paused; the displayed image keeps its own source.':!session?'Select or create a saved-frame session below.':`${session.synthetic?'Synthetic simulator':'Saved-frame replay · offline'} · ${stage}${session.counts?` · ${session.counts.accepted} accepted · ${session.counts.rejected} rejected this attempt`:''}${!session.fresh?' · last known state':''}${session.error?' · '+session.error:''}${session.product&&!session.current?' · showing the last committed image while processing is incomplete':''}${!session.product?' · waiting for the first accepted frame':''}${source&&source.session_id!==session.session_id?' · displayed image is from the previous source until this selection is ready':''}`;
 }
 async function follow(){
  if(uploading||!pendingSession||!$('display-follow').checked)return;
  const next=pendingSession;pendingSession=null;lastAttempt=sessionKey(next);
  await load(JSON.stringify({session_id:next.session_id,product:next.product}),'application/json',next);
 }
 const say=text=>$('display-status').textContent=text;
 function config(){
  return {mode:$('display-mode').value,curve:$('display-curve').value,strength:Number($('display-strength').value),black:Number($('display-black').value),white:Number($('display-white').value),coverage:Number($('display-coverage').value),crop:$('display-crop').checked,
   reference:$('display-ref-confirm').checked?['x','y','w','h'].map(k=>Number($('display-ref-'+k).value)):null,reference_confirmed:$('display-ref-confirm').checked};
 }
 async function load(body,kind,following=null){
  if(uploading)return;const previous=source,previousConfig=source?config():null,previousPreset=$('display-preset').value,dimmed=$('display-dim').checked;uploading=true;clearTimeout(timer);generation++;controller?.abort();say('Verifying FITS, coverage and provenance; preparing a cached display…');
  $('display-content').inert=!following;
  $('display-file').disabled=true;
  try{
   const auth=await fetch('/api/settings/v1',{cache:'no-store'}).then(r=>r.json());
   const response=await fetch(base,{method:'POST',headers:{'Content-Type':kind,'X-OpenSeestar-CSRF':auth.csrf_token},body,signal:AbortSignal.timeout(60000)});
   if(response.status===401){location.href='/access?return=%2Fimaging';return;}
   const result=await response.json();if(!response.ok)throw new Error(result.error||'Display preparation failed');
   if(following&&(!$('display-follow').checked||sessionKey(following)!==sessionKey(session)))return;
   source={...result,...(following?{session_id:following.session_id,product:following.product}:{})};
   if(!following||!previous)reset(false);
   if(following){$('display-ref-confirm').checked=false;}
   $('display-dim').checked=dimmed;$('display-image').classList.toggle('display-dimmed',dimmed);document.body.classList.add('has-scientific-display');$('display-content').hidden=false;$('display-kind').hidden=false;
   if(!await render())throw new Error('The prepared source could not be displayed.');
   $('display-file-picker').open=false;if(!following)$('display-title').scrollIntoView({block:'start'});
  }catch(e){source=previous;if(!previous){$('display-content').hidden=true;$('display-kind').hidden=true;document.body.classList.remove('has-scientific-display');}if(previousConfig&&!following){for(const key of ['mode','curve','strength','black','white','coverage'])$('display-'+key).value=previousConfig[key];$('display-preset').value=previousPreset;$('display-strength-value').value=previousConfig.strength;$('display-crop').checked=previousConfig.crop;$('display-ref-confirm').checked=previousConfig.reference_confirmed;if(previousConfig.reference)['x','y','w','h'].forEach((k,i)=>$('display-ref-'+k).value=previousConfig.reference[i]);}say((e.name==='TimeoutError'?'Display preparation timed out.':e.message)+' Scientific files are unchanged; '+(previous?'a previous valid view is retained.':'no new preview was displayed.')+(following?' Use Refresh sessions to retry the display only.':''));}
  finally{uploading=false;$('display-content').inert=false;$('display-file').disabled=false;$('display-file').value='';follow();}
 }
 function reset(redraw=true){
  for(const key of ['mode','curve','strength','black','white','coverage'])$('display-'+key).value=source?.defaults[key]??{mode:'linked',curve:'asinh',strength:2,black:.1,white:99.9,coverage:.95}[key];
  $('display-preset').value='linked';$('display-crop').checked=true;$('display-ref-confirm').checked=false;$('display-dim').checked=false;$('display-image').classList.remove('display-dimmed');
  $('display-strength-value').value=$('display-strength').value;if(redraw)schedule();
 }
 async function render(){
  if(!source)return;const current=++generation,chosen=source;controller?.abort();controller=new AbortController();
  const query='?settings='+encodeURIComponent(JSON.stringify(config())),url=`${base}/${source.id}`;say('Updating display from cached pixels…');
  try{
   const response=await fetch(url+'/histogram'+query,{cache:'no-store',signal:controller.signal});let info=await response.json(),previewQuery=query,fallback='';
   if(!response.ok)throw new Error(info.error||'Display unavailable');
   if(info.settings.crop&&!info.recommended_crop_xywh)fallback='No reliable rectangular crop is available; showing the full field with coverage masking. ';
   if(info.settings.crop&&info.retained_field_fraction<.7){
    fallback=`Reliable crop would retain ${(info.retained_field_fraction*100).toFixed(1)}%; showing the full field with coverage masking instead. `;
    previewQuery='?settings='+encodeURIComponent(JSON.stringify({...info.settings,crop:false}));
    const full=await fetch(url+'/histogram'+previewQuery,{cache:'no-store',signal:controller.signal});info=await full.json();if(!full.ok)throw new Error(info.error||'Full field unavailable');
   }
   const probe=new Image();probe.src=url+'/preview'+previewQuery;await probe.decode();
   if(current!==generation||chosen!==source)return 'superseded';
   if(chosen.session_id&&$('display-follow').checked&&sessionKey(chosen)!==sessionKey(session))return false;
   if(info.source_sha256!==chosen.sha256)throw new Error('Displayed source changed unexpectedly');
   $('display-image').src=probe.src;$('display-image').hidden=false;$('display-download').href=probe.src;
   $('display-kind').textContent=`${chosen.representation} · ${chosen.calibration}`;
   $('display-intro').textContent=[`${chosen.width} × ${chosen.height} stored pixels`,...(Number.isInteger(chosen.accepted)?[`${chosen.accepted} accepted${Number.isInteger(chosen.rejected)?', '+chosen.rejected+' rejected':''}`]:[]),...(Number.isFinite(chosen.integration_seconds)?[`${(chosen.integration_seconds/60).toFixed(1)} min nominal integration`]:[])].join(' · ');
   $('display-provenance').textContent=chosen.synthetic?'SYNTHETIC · NOT A TELESCOPE OBSERVATION':chosen.session_id?'SAVED-FRAME REPLAY · OFFLINE':'SAVED DERIVED PIXELS · DISPLAY ONLY';
   const [x,y,w,h]=info.crop_xywh;
   $('display-summary').textContent=`${fallback}Stored field ${x}, ${y} · ${w} × ${h} px · ${(info.retained_field_fraction*100).toFixed(2)}% retained. Coverage ≥${info.coverage_threshold}/${source.maximum_coverage}. ${info.masked_display_pixels} transparent display cells. Low/high display clipping: ${info.clipped_low_fraction.map(v=>(v*100).toFixed(2)).join('/')}% / ${info.clipped_high_fraction.map(v=>(v*100).toFixed(2)).join('/')}% RGB.`;
   $('display-colour-note').textContent=info.reference?'Explicit patch colour assumption active; emission-free status is unknown. Gradients remain.':info.settings.mode==='independent'?'Independent channel curves alter relative colour. This is a diagnostic presentation, not colour calibration.':'Linked transfer; the uncalibrated sensor pedestal and genuine colour gradients may remain. No white balance or background extraction.';
   $('display-reference-info').textContent=info.reference?`Patch medians ${info.reference.channel_medians.map(v=>v.toFixed(2)).join(', ')} ADU; display gains ${info.reference.gains.map(v=>v.toFixed(4)).join(', ')}. No scientific subtraction.`:'';
   const max=Math.max(1,...info.histogram.bins);
   $('display-histogram').replaceChildren(...info.histogram.bins.map((n,i)=>{const e=document.createElementNS('http://www.w3.org/2000/svg','rect');for(const[k,v]of Object.entries({x:i*10,y:100-n/max*98,width:9,height:n/max*98}))e.setAttribute(k,String(v));return e;}));
   $('display-metadata').textContent=JSON.stringify({source,display:info},null,2);
   say(`Display ready · ${(info.variant_seconds*1000).toFixed(0)} ms ${info.cache_hit?'cache lookup · cached variant':'render'}. Scientific FITS unchanged.`);
   return true;
  }catch(e){if(current!==generation||e.name==='AbortError')return 'superseded';say((e.message||'Display update failed')+' Previous valid pixels remain visible.');return false;}
 }
 function schedule(){ $('display-preset').value='custom';clearTimeout(timer);generation++;controller?.abort();$('display-strength-value').value=$('display-strength').value;timer=setTimeout(render,180);}
 $('display-file').onchange=()=>{const file=$('display-file').files[0];if(!file)return;if(file.size<2880||file.size>162262144){say('Choose a scientific stack FITS up to 162 MB. No file was uploaded.');return;}$('display-follow').checked=false;pendingSession=null;sessionStatus();load(file,'application/fits');};
 for(const key of ['mode','curve','strength','black','white','coverage','crop','ref-x','ref-y','ref-w','ref-h','ref-confirm'])$('display-'+key).addEventListener('input',schedule);
 $('display-dim').onchange=()=>$('display-image').classList.toggle('display-dimmed',$('display-dim').checked);
 $('display-preset').onchange=()=>{const preset=$('display-preset').value;reset(false);if(preset==='detail'){ $('display-mode').value='independent';$('display-strength').value='3';$('display-white').value='99.5';}schedule();$('display-preset').value=preset;};
 $('display-reset').onclick=()=>{reset(false);schedule();$('display-preset').value='linked';};
 document.addEventListener('openseestar:session-stack',event=>{
  session=event.detail;sessionStatus();
  pendingSession=$('display-follow').checked&&session?.fresh&&session.product&&sessionKey(session)!==lastAttempt?session:null;follow();
 });
 $('display-follow').onchange=()=>{lastAttempt='';pendingSession=$('display-follow').checked&&session?.fresh&&session.product?session:null;sessionStatus();follow();};
 document.addEventListener('openseestar:refresh-display',()=>{lastAttempt='';});
 document.addEventListener('openseestar:inspect-stack',event=>{$('display-follow').checked=false;pendingSession=null;sessionStatus();load(JSON.stringify(event.detail),'application/json');});
}

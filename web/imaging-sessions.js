// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {imageGallery} from '/image-library.js';
import {downloadCaptureFile} from '/existing-preview.js';
const base='/api/imaging/sessions/v1';
const $=id=>document.getElementById(id);
const el=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
const live=s=>s&&['running','pause_pending','paused','stopping','processing'].includes(s.state);
const label=s=>`${s.target?.name||'Camera '+(s.plan?.camera??'originals')} · ${s.source==='synthetic_fixture'?'synthetic acquisition':'saved originals'} · ${s.state.replaceAll('_',' ')} · ${s.created_at.slice(0,16).replace('T',' ')}`;

export function creationFailureMessage(error){
 const rejected=Number.isInteger(error.status)&&error.status>=400&&error.status<500&&error.status!==408;
 return error.message+(rejected?'':' If the response was lost, check saved sessions before creating another.');
}

export function imagingSessions({api,selection,simulation,onSaved}){
 let sessions=[],selected=null,pending=false,refreshing=false,fresh=false,productKey='',generation=0,createRequest=null,savedRequest=null,lastError=false,originals=0,inputs=[],inputsFresh=false,recipeSession=null,importRequest=null;
 let selectedExplicitly=false,libraryFollow=null;
 function galleryMode(){const follow=$('display-follow');if(document.body.dataset.task==='images'){if(libraryFollow===null){libraryFollow=follow.checked;follow.checked=false;follow.dispatchEvent(new Event('change'));}}else if(libraryFollow!==null){follow.checked=libraryFollow;libraryFollow=null;follow.dispatchEvent(new Event('change'));}}
 galleryMode();
 const gallery=imageGallery($('sessions-gallery'),{kind:'session',onOpen:key=>{if(pending)return;selectedExplicitly=true;$('sessions-list').value=key;selected=sessions.find(s=>s.id===key);productKey='';generation++;paint();$('sessions-state').focus({preventScroll:true});$('sessions-detail').scrollIntoView({block:'start'});}});
 const status=message=>{$('sessions-status').textContent=message;};
 const roles=['dark','flat','bias','dark_flat','bad_pixel_map'];
 const recipe=()=>({version:2,colour:$('sessions-colour').value,debayer:'bilinear',weighting:$('sessions-weighting').value,black_level:$('sessions-black').value,calibration:Object.fromEntries(roles.map(role=>[role,$('sessions-master-'+role).value||null]))});
 const roleNames={dark:'Master dark',flat:'Master flat',bias:'Master bias',dark_flat:'Master dark-flat',bad_pixel_map:'Defect map'};
 for(const role of roles){const label=el('label',roleNames[role]),select=el('select');select.id='sessions-master-'+role;select.append(new Option('None',''));label.append(select);$('sessions-calibration-options').append(label);}
 function paintInputs(){
  const key=JSON.stringify(inputs.map(i=>[i.id,i.sha256]));
  if($('sessions-imported-inputs').dataset.key===key)return;
  $('sessions-imported-inputs').dataset.key=key;
  for(const role of roles){const select=$('sessions-master-'+role),prior=select.value;select.replaceChildren(new Option('None',''),...inputs.filter(i=>i.role===role).map(i=>new Option(`${i.id.slice(0,8)} · ${i.width}×${i.height} · ${i.metadata.EXPTIME??'?'} s · gain ${i.metadata.GAIN??'?'}`,i.id)));select.value=prior;}
  $('sessions-imported-inputs').replaceChildren(...inputs.filter(i=>i.role==='light').map(i=>{const label=el('label'),check=el('input');check.type='checkbox';check.value=i.id;label.append(check,document.createTextNode(`${i.id.slice(0,8)} · ${i.metadata.ORIGSRC==='SYNTHETIC'?'synthetic':'saved input'} · ${i.width}×${i.height} · CFA ${i.cfa.state}${i.cfa.pattern?' '+i.cfa.pattern:''}`));return label;}));
  $('sessions-master-details').replaceChildren(...inputs.filter(i=>i.role!=='light').map(i=>{const row=el('details');row.append(el('summary',`${i.role.replaceAll('_',' ')} · ${i.id.slice(0,8)}${i.metadata.ORIGSRC==='SYNTHETIC'?' · synthetic':''}`));const pre=el('pre',JSON.stringify({sha256:i.sha256,cfa:i.cfa,metadata:i.metadata},null,2));pre.className='sessions-provenance';row.append(pre);return row;}));
 }
 async function refreshInputs(){try{const data=await api('/api/imaging/inputs/v1');inputs=data.inputs;inputsFresh=true;paintInputs();if(data.recovery_errors)$('sessions-input-status').textContent=`${data.recovery_errors} imported-input records could not be read; originals retained.`;}catch(e){inputsFresh=false;$('sessions-input-status').textContent=e.message;}}
 function download(kind,text,path=kind){
  const a=el('a',text);a.className='button';a.href=`${base}/${selected.id}/${path}`;a.dataset.captureDownload=kind;
  if(kind==='fits'&&selected.product)a.href+='?product='+selected.product.id;
  a.download=`Asterielle-session-${selected.id}-${path.replaceAll('/','-')}.${kind==='metadata'?'json':kind==='preview'?'png':'fits'}`;
  a.onclick=event=>{event.preventDefault();downloadCaptureFile(a,status);};return a;
 }
 function creationGate(){
  const count=selection().count;
  $('sessions-create').disabled=pending||!simulation()||!Number.isInteger(count)||count<1||count>20;
 }
 function paint(){
  const browse=document.body.dataset.task==='images'&&!selectedExplicitly;
  gallery.render(sessions,{current:fresh});
  const choices=$('sessions-list'),old=selected?.id||choices.value,key=JSON.stringify([browse,sessions.map(s=>[s.id,s.revision])]);
  if(choices.dataset.key!==key){choices.dataset.key=key;choices.replaceChildren(...(browse?[new Option('Choose a session to inspect','')]:[]),...sessions.map(s=>new Option(label(s),s.id)));if(sessions.some(s=>s.id===old))choices.value=old;}
  if(browse)choices.value='';selected=browse?null:sessions.find(s=>s.id===choices.value)||null;
  $('sessions-apply-recipe').disabled=pending||!selected||live(selected)||!fresh||!inputsFresh;
  if(sessions.length&&$('sessions-setup').dataset.hasSessions!=='true'){$('sessions-setup').open=false;$('sessions-setup').dataset.hasSessions='true';}
  creationGate();
  $('sessions-source-note').textContent=simulation()?'Uses the camera, exposure, gain, count and target from Configure capture (1–20 frames). Synthetic star fields; real offline registration.':'Select Simulator in session tools to configure synthetic acquisition, or process saved originals below. Hardware sequence execution is disabled.';
  $('sessions-select-label').hidden=!sessions.length;$('library-session-selector').hidden=!sessions.length;$('sessions-detail').hidden=!selected;
  $('sessions-recovery').hidden=!sessions.some(s=>s.state==='interrupted');
  if(!selected){document.dispatchEvent(new CustomEvent('openseestar:session-stack',{detail:null}));return;}
  const s=selected,counts=s.counts,active=live(s),known=Object.values(counts).reduce((a,b)=>a+b,0);
  document.dispatchEvent(new CustomEvent('openseestar:session-stack',{detail:{session_id:s.id,product:s.product?.id||null,state:s.state,processing:s.processor?.state||'unknown',error:s.processing_error||s.error||'',current:s.product_current,counts:s.counts,fresh,synthetic:s.input_sources?.includes('synthetic_fixture')||s.source==='synthetic_fixture'}}));
  $('sessions-qualification-panel').hidden=s.source!=='imported_fits';$('sessions-qualify').disabled=pending||!fresh||s.state!=='ready';
  $('sessions-qualification-status').textContent=s.saved_qualification?'Recorded hash-scoped CFA evidence attached · saved-frame affine profile. No calibration inferred.':'No recorded qualification attached; unknown CFA remains scalar in Auto.';
  if(recipeSession!==s.id){
   recipeSession=s.id;const r=s.recipe;
   if(r){$('sessions-colour').value=r.colour;$('sessions-weighting').value=r.weighting;$('sessions-black').value=r.black_level;for(const role of roles)$('sessions-master-'+role).value=r.calibration[role]||'';}
   $('sessions-calibration-status').textContent=r?'Configured recipe: '+r.colour+' · '+r.weighting+' weights. Apply changes only when the local job is stopped.':'Legacy v1 scalar recipe. Applying these controls upgrades processing only; original acquisition is never repeated.';
  }
  $('sessions-badge').textContent=s.source==='synthetic_fixture'?'SYNTHETIC CAPTURE · REAL PROCESSING':s.input_sources?.includes('synthetic_fixture')?'SAVED SYNTHETIC INPUTS · REAL PROCESSING':'SAVED ORIGINALS · OFFLINE PROCESSING';
  $('sessions-state').textContent=`${s.state.replaceAll('_',' ')}${s.phase!=='idle'?' · '+s.phase.replaceAll('_',' '):''}${!fresh?' · last known state':''}`;
  $('sessions-progress').max=known;$('sessions-progress').value=known-counts.pending-counts.capturing-counts.importing;
  $('sessions-counts').textContent=`${s.originals}/${known} originals saved · ${counts.accepted} accepted · ${counts.rejected} rejected · ${counts.failed} failed · ${counts.unknown} unknown · ${counts.pending} pending`;
  $('sessions-error').hidden=!s.error;$('sessions-error').textContent=s.error||'';
  $('sessions-stage-states').textContent=s.acquisition?`Acquisition: ${s.acquisition.state} · Processing: ${s.processor?.state||'unknown'}${s.product_incomplete?' · partial session':''}${s.product&&!s.product_current?' · displayed stack is stale':''}`:'';
  $('sessions-processing-error').hidden=!s.processing_error;$('sessions-processing-error').textContent=s.processing_error||'';
  const p=s.product?(s.product.processing||(s.product_current&&s.processing?.sha256===s.product.sha256?s.processing:null)):s.processing;
  const calibration=p?.calibration||[],blackOnly=p?.recipe?.black_level==='metadata';$('sessions-active-calibration').hidden=!calibration.length&&!blackOnly;
  $('sessions-active-calibration').textContent=calibration.length?'Displayed product calibration: '+calibration.map(c=>`${c.role.replaceAll('_',' ')} ${c.sha256.slice(0,8)}`).join(' · '):blackOnly?'Displayed product: metadata black-level subtraction; no calibration masters.':'';
  $('sessions-unknown').hidden=!counts.unknown;
  const actual=p?.actual_integration_seconds,requested=p?.requested_integration_seconds;
  $('sessions-integration').textContent=p?p.accepted===0?'No usable frames for a stack. Review rejection reasons under Original frames & quality. Originals remain saved.':`${actual===null?'Actual integration unknown':actual+' s actual integration'}${requested===null?'':' · '+requested.toFixed(2)+' s requested integration'} · ${p.accepted} contributing frames${s.product_current?'':' · previous product; reprocess to update'}`:s.product?'Previous product retained; integration metadata unavailable. Inspect FITS provenance.':'The first verified original is processed before the next synthetic exposure. No stack has been produced yet.';
  $('sessions-start').hidden=s.state!=='ready';$('sessions-pause').hidden=!['running','pause_pending'].includes(s.state);
  $('sessions-resume').hidden=!['paused','interrupted','stopped','error'].includes(s.state);
  $('sessions-stop').hidden=!active;$('sessions-process').hidden=!s.originals||active;
  for(const id of ['sessions-start','sessions-pause','sessions-resume','sessions-stop','sessions-process'])$(id).disabled=pending||!fresh;
  $('sessions-pause').disabled||=s.state==='pause_pending';
  $('sessions-exposure').hidden=s.phase!=='synthetic_exposure';
  if(s.phase==='synthetic_exposure'){
   const elapsed=Math.max(0,(Date.now()-Date.parse(s.exposure_started_at))/1000),fraction=Math.min(1,elapsed/s.simulated_wait_seconds);
   $('sessions-exposure').value=fraction;$('sessions-exposure-note').textContent=`Synthetic frame ${s.current_frame}: ${Math.round(fraction*100)}% of accelerated fixture wait. Requested exposure ${s.plan.duration_seconds} s; this is not measured exposure time.`;
  }else $('sessions-exposure-note').textContent=s.phase==='preserving_originals'?`Verifying and preserving saved frame ${s.current_frame}. No acquisition is being performed.`:s.state==='processing'?'Measuring stars, registering frames and combining aligned intensities…':'';
  $('sessions-downloads').replaceChildren(download('metadata','Session metadata'));
  const frameKey=JSON.stringify(s.frames);
  if($('sessions-frames').dataset.key!==frameKey){
   $('sessions-frames').dataset.key=frameKey;
   $('sessions-frames').replaceChildren(...s.frames.map(f=>{
    const row=el('li'),text=el('p',`Frame ${f.index} · ${f.state}${f.reason?' · '+f.reason:''}`);row.append(text);
    if(f.quality)row.append(el('p',`${f.quality.star_count} stars · FWHM ${f.quality.median_fwhm.toFixed(2)} processing pixels${f.registration?' · '+f.registration.matched_stars+' matched · RMS '+f.registration.rms_pixels.toFixed(3)+' px':''}`));
    if(f.original_sha256)row.append(download('original','Original FITS',`original/${f.id}`));return row;
   }));
  }
  $('sessions-product').hidden=!s.product;
  $('sessions-inspect-display').disabled=!!s.product?.transient;
  if(s.product){
   $('sessions-product-label').textContent=`${s.product.combined?'Registered mean stack':'One accepted reference · no multi-frame stack'}${s.product.transient?' · preview in progress':s.product_current?'':' · previous product'} · ${p?.representation||'representation unavailable'}`;
   if(!s.product.transient)$('sessions-downloads').append(download('fits','Stack / reference FITS'));
   $('sessions-product-warning').textContent=s.source==='synthetic_fixture'||s.input_sources?.includes('synthetic_fixture')?'SYNTHETIC INPUT · NOT A TELESCOPE OBSERVATION':p?.representation==='linear Bayer RGB'?'BAYER-DERIVED RGB · NO WHITE BALANCE':p?.representation?'LINEAR SCALAR INTENSITY · COLOUR UNVERIFIED':'REPRESENTATION UNAVAILABLE · INSPECT FITS PROVENANCE';
   $('sessions-image').alt=`${p?.representation||'Representation unavailable'} processed preview · ${s.input_sources?.includes('synthetic_fixture')?'synthetic inputs':'saved inputs'}`;
   const nextKey=JSON.stringify([s.id,s.product.id,$('sessions-stretch').value]);
   if(nextKey!==productKey){productKey=nextKey;showProduct(s,nextKey);}
  }else{productKey='';$('sessions-image').removeAttribute('src');}
 }
 async function showProduct(s,key){
  const current=++generation,stretch=$('sessions-stretch').value;
  $('sessions-product-status').textContent='Verifying processed pixels…';$('sessions-image').hidden=true;$('sessions-histogram').hidden=true;
  try{
   const histogram=await api(`${base}/${s.id}/histogram?stretch=${stretch}&product=${s.product.id}`);
   const probe=new Image();probe.src=`${base}/${s.id}/preview?stretch=${stretch}&product=${s.product.id}`;await probe.decode();
   if(current!==generation||productKey!==key)return;
   $('sessions-image').src=probe.src;$('sessions-image').hidden=false;
   const max=Math.max(1,...histogram.bins);
   $('sessions-histogram').replaceChildren(...histogram.bins.map((count,index)=>{const rect=document.createElementNS('http://www.w3.org/2000/svg','rect'),height=count/max*140;for(const [name,value] of Object.entries({x:index*10,y:145-height,width:9,height}))rect.setAttribute(name,String(value));return rect;}));
   $('sessions-histogram').hidden=false;$('sessions-product-status').textContent=`Linear ${histogram.histogram_source||'scalar intensity'}: ${histogram.minimum.toFixed(2)}–${histogram.maximum.toFixed(2)} ADU · mean ${histogram.mean.toFixed(2)}. ${histogram.display_channel_offsets?'Display-only background offsets: '+histogram.display_channel_offsets.map(v=>v.toFixed(2)).join(', ')+' ADU. These are not sensor black levels.':'Display stretch changes this preview only.'}`;
  }catch{if(current===generation){$('sessions-product-status').textContent='Processed preview could not be verified. Originals and the committed FITS product are retained. Change stretch or refresh to retry.';}}
 }
 async function refresh(){
  if(document.hidden||refreshing||pending)return;
  refreshing=true;
  try{const wasFresh=fresh,data=await api(base);sessions=data.sessions;fresh=true;paint();const count=sessions.reduce((n,s)=>n+s.originals,0);if(count!==originals){originals=count;onSaved?.();}if(lastError){status('Session state refreshed. No acquisition was replayed.');lastError=false;}else if(!wasFresh)status(sessions.length?'Saved local sessions loaded.':'No processing/import sessions yet. Individual capture-run images are listed separately under Saved captures.');if(data.recovery_errors)status(`${data.recovery_errors} local journals could not be read. Files were retained; other sessions are available.`);}
  catch(e){fresh=false;lastError=true;status(e.message);paint();}finally{refreshing=false;}
 }
 async function perform(action){
  if(!selected||pending||!fresh)return;
  pending=true;paint();status('Saving session transition…');
  try{const result=await api(base,{action,session_id:selected.id});sessions=sessions.map(s=>s.id===result.id?result:s);status('Session state saved.');onSaved?.();if(action==='start'&&$('display-follow').checked)$('display-title').scrollIntoView({block:'start'});}
  catch(e){fresh=false;status(e.message+' Reload state before another action. No automatic retry was made.');}
  finally{pending=false;paint();refresh();}
 }
 $('sessions-create').onclick=async()=>{
  if(pending||!simulation())return;
  if(!$('sessions-confirm').checked){status('Confirm synthetic acquisition before creating a session.');return;}
  const plan=selection(),settings=recipe(),signature=JSON.stringify([plan,settings]);
  if(!createRequest||createRequest.signature!==signature)createRequest={signature,id:crypto.randomUUID()};
  pending=true;paint();
  try{const result=await api(base,{action:'create_simulation',plan,recipe:settings,request_id:createRequest.id,confirmed_simulation:true});
   createRequest=null;sessions=[result,...sessions.filter(s=>s.id!==result.id)];selected=result;selectedExplicitly=true;fresh=true;status('Session saved. Press Start to capture synthetic star fields.');
  }catch(e){status(creationFailureMessage(e));}
  finally{pending=false;paint();}
 };
 $('sessions-select-saved').onclick=async()=>{
  if(pending)return;pending=true;$('sessions-select-saved').disabled=true;
  try{
   const data=await api('/api/captures/v1');
   $('sessions-saved-options').replaceChildren(...data.captures.filter(c=>c.state==='available'&&c.fits_available).map(c=>{
    const label=el('label'),check=el('input');check.type='checkbox';check.value=c.id;
    label.append(check,document.createTextNode(`Camera ${c.camera} · ${c.source==='synthetic_fixture'?'synthetic':c.source==='native_alpaca'?'recorded telescope':'source unknown'} · ${c.width}×${c.height} · ${c.received_at||c.id.slice(0,8)}`));return label;
   }));
   $('sessions-saved-picker').hidden=false;status(data.captures.length?'Choose compatible originals in the desired reference order. First usable frame is the reference.':'No saved originals yet. Generate a synthetic session or capture during an authorized hardware session.');
  }catch(e){status(e.message);}finally{pending=false;$('sessions-select-saved').disabled=false;paint();}
 };
 $('sessions-import').onclick=async()=>{
  if(pending)return;const ids=[...$('sessions-saved-options').querySelectorAll('input:checked')].map(c=>c.value);
  if(!ids.length||ids.length>20){status('Select 1–20 original frames.');return;}
  const settings=recipe(),signature=JSON.stringify([ids,settings]);if(!savedRequest||savedRequest.signature!==signature)savedRequest={signature,id:crypto.randomUUID()};
  pending=true;paint();
  try{const result=await api(base,{action:'create_saved',recipe:settings,request_id:savedRequest.id,capture_ids:ids});savedRequest=null;sessions=[result,...sessions.filter(s=>s.id!==result.id)];selected=result;selectedExplicitly=true;fresh=true;$('sessions-saved-picker').hidden=true;status('Saved sources selected. Start verifies and preserves their FITS exports, then runs offline processing only.');}
  catch(e){status(e.message+' Originals are unchanged.');}finally{pending=false;paint();}
 };
 for(const action of ['start','pause','resume','stop','process'])$('sessions-'+action).onclick=()=>perform(action);
 $('sessions-list').onchange=()=>{selectedExplicitly=!!$('sessions-list').value;selected=sessions.find(s=>s.id===$('sessions-list').value);productKey='';generation++;paint();};
 $('sessions-inspect-display').onclick=()=>{if(selected?.product&&!selected.product.transient)document.dispatchEvent(new CustomEvent('openseestar:inspect-stack',{detail:{session_id:selected.id,product:selected.product.id}}));};
 $('sessions-qualify').onclick=async()=>{
  if(pending||!selected||selected.state!=='ready')return;
  const file=$('sessions-qualification-file').files[0];if(!file||file.size>3500){status('Choose a recorded qualification JSON up to 3500 bytes.');return;}
  pending=true;paint();
  try{const qualification=await file.text(),result=await api(base,{action:'qualify_saved',session_id:selected.id,qualification});sessions=sessions.map(s=>s.id===result.id?result:s);status('Recorded qualification attached. Start processes saved originals only.');}
  catch(e){status(e.message+' No original was modified.');}finally{pending=false;paint();}
 };
 $('sessions-stretch').onchange=()=>{productKey='';paint();};
 $('sessions-refresh').onclick=()=>{productKey='';document.dispatchEvent(new Event('openseestar:refresh-display'));refresh();};
 $('sessions-apply-recipe').onclick=async()=>{
  if(pending||!selected||live(selected))return;pending=true;paint();
  try{const result=await api(base,{action:'configure_processing',session_id:selected.id,recipe:recipe()});sessions=sessions.map(s=>s.id===result.id?result:s);status('Recipe saved. Reprocess to apply; no acquisition is repeated.');}
  catch(e){status(e.message);}finally{pending=false;paint();}
 };
 $('sessions-upload').onclick=async()=>{
  if(pending)return;const files=[...$('sessions-input-files').files],role=$('sessions-input-role').value;
  if(!files.length||files.length>20||files.some(f=>f.size<2880||f.size>40*1024*1024)){$('sessions-input-status').textContent='Choose 1–20 FITS files, each at most 40 MiB.';return;}
  pending=true;paint();
  try{const settings=await api('/api/settings/v1');
   for(let i=0;i<files.length;i++){
    $('sessions-input-status').textContent=`Verifying and importing ${i+1}/${files.length}…`;
    const response=await fetch('/api/imaging/inputs/v1/'+role,{method:'POST',headers:{'Content-Type':'application/fits','X-OpenSeestar-CSRF':settings.csrf_token},body:files[i],signal:AbortSignal.timeout(60000)});
    const result=await response.json();if(!response.ok)throw new Error(result.error||'Import failed');
   }
   $('sessions-input-status').textContent='Original FITS bytes imported and verified. No telescope was contacted.';$('sessions-input-files').value='';
  }catch(e){$('sessions-input-status').textContent=e.message+' Previously imported originals remain saved.';}
  finally{pending=false;await refreshInputs();paint();}
 };
 $('sessions-from-inputs').onclick=async()=>{
  if(pending||!inputsFresh)return;const ids=[...$('sessions-imported-inputs').querySelectorAll('input:checked')].map(c=>c.value),settings=recipe();
  if(!ids.length||ids.length>20){status('Choose 1–20 imported light frames.');return;}
  const signature=JSON.stringify([ids,settings]);if(!importRequest||importRequest.signature!==signature)importRequest={signature,id:crypto.randomUUID()};
  pending=true;paint();
  try{const result=await api(base,{action:'create_imported',input_ids:ids,recipe:settings,request_id:importRequest.id});importRequest=null;sessions=[result,...sessions.filter(s=>s.id!==result.id)];selected=result;selectedExplicitly=true;fresh=true;status('Imported-light session saved. Start processes saved files only.');}
  catch(e){status(e.message);}finally{pending=false;paint();}
 };
 window.addEventListener('hashchange',()=>{galleryMode();if(document.body.dataset.task==='images')selectedExplicitly=false;paint();});
 setInterval(refresh,1000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
 for(const event of ['input','change','click'])$('imaging-form').addEventListener(event,creationGate);
 $('imaging-source').addEventListener('change',paint);refreshInputs().then(()=>{recipeSession=null;paint();});refresh();
 return {refresh};
}

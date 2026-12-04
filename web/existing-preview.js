// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {installImageView} from '/image-view.js';
import {sampleAge} from '/sample-age.js';

// One browser's saved-file preparations share the backend's single-reader budget.
// This queue is never used for telescope commands or automatic retries.
let savedImageRead=Promise.resolve();
export function withSavedImageRead(work){const next=savedImageRead.then(work);savedImageRead=next.catch(()=>{});return next;}

const $ = id => document.getElementById(id);
const cameraName = number => number === 0 ? 'Telephoto camera' : 'Wide-angle camera';
const optionName = number => number === 0 ? '0 · Telephoto' : '1 · Wide-angle';
const messages = {
  checking: 'Checking for an existing exposure…',
  no_frame: 'The camera has no completed exposure available.',
  disconnected: 'The camera connection ended. The image was cleared.',
  unsupported: 'The driver does not support this read.',
  camera_busy: 'Wait until the camera is idle.',
  cancelled: 'The image read was cancelled.',
  expired: 'The retained image expired. You can read the buffer again.',
  error: 'The image could not be read.',
};
const readErrors = {
  timeout: 'The camera did not finish sending the image in time.',
  unsupported_format: 'This camera returned an image format Asterielle cannot display yet.',
  response_limit: 'The image exceeds the size limits for this reader.',
  malformed_image: 'The camera sent incomplete or invalid image data.',
  malformed_response: 'The camera sent an invalid response.',
  correlation_error: 'The camera response did not match this request.',
  qualification_changed: 'The driver or image format has changed. This camera needs a new qualification.',
};

function write(id, value) {
  const el = $(id);
  if (el.textContent !== value) el.textContent = value;
}

export function placeExistingPreview(enabled) {
  const slot = $('existing-preview-slot');
  const panel = $('preview').closest('.preview-panel');
  const parent = enabled ? slot : $('observatory-view');
  if (panel.parentElement !== parent) parent.prepend(panel);
  slot.hidden = !enabled;
}

export function paintExistingPreview(profile, busy, elapsed) {
  const preview = profile?.preview;
  const img = $('preview');
  const select = $('preview-camera-select');
  placeExistingPreview(Boolean(preview)||Boolean(savedCapture)||!$('capture-library').hidden);
  if(paintSavedCapture())return;
  $('preview-tools').hidden = !preview;
  if (!preview) {
    img.removeAttribute('src');
    img.parentElement.hidden = false;
    $('preview-readiness').hidden = true;
    return;
  }

  const native = preview.source === 'native_alpaca';
  const numbers = native ? preview.interfaces.map(item => item.number) : preview.cameras;
  const options = numbers.join(',');
  if (select.dataset.cameras !== options) {
    const previous = preview.acquisition?.enabled ? String(preview.acquisition.camera) : select.value;
    select.replaceChildren(...numbers.map(number => new Option(optionName(number), number)));
    if (numbers.some(number => String(number) === previous)) select.value = previous;
    select.dataset.cameras = options;
  }
  const selected = select.value === '' ? null : Number(select.value);
  const eligible = preview.cameras.includes(selected);
  paintReadiness(preview, selected, busy, elapsed);
  select.disabled = !numbers.length;
  $('preview-read').disabled = busy || !eligible;

  const reading = select.value === ''
    ? preview.readings.find(item => item.state === 'disconnected')
    : preview.readings.find(item => item.number === Number(select.value));
  const age = reading?.received_at
    ? Math.floor(sampleAge(reading.id, reading.received_at, reading.age_seconds + elapsed))
    : null;
  const state = reading?.state;
  const url = state === 'available' && age !== null && age < 120 && /^[a-f0-9]{32}$/.test(reading.id)
    ? '/api/preview/v1/frame/' + reading.id : null;
  const failed = url && img.dataset.failedPreview === url;
  const expectedSource = native ? 'native_alpaca' : 'synthetic_fixture';
  const fixtureAcquisition=reading?.kind==='acquisition'&&reading.source==='synthetic_fixture';
  const real=native&&!fixtureAcquisition;
  const show = Boolean(url && !failed && (reading.source === expectedSource||fixtureAcquisition));
  if (show) {
    if (img.getAttribute('src') !== url) img.setAttribute('src', url);
    img.alt = (real ? reading.kind==='acquisition'?'New Alpaca exposure · ':'Existing Alpaca exposure · ' : 'Synthetic exposure fixture · ') + cameraName(reading.number);
  } else {
    img.removeAttribute('src');
  }
  const stale = show && (reading.freshness === 'stale' || age >= 30);
  img.hidden = !show;
  img.parentElement.hidden = native && !show && !reading;
  img.parentElement.classList.toggle('unavailable', !show);
  $('preview-empty').hidden = show;
  $('preview-warning').hidden = !stale;
  document.querySelector('.watermark').hidden = !show || real;
  write('preview-title', reading?.kind==='acquisition'?'Your photograph':'Last exposure');
  write('preview-provenance', real ? (selected === null ? 'ALPACA' : `ALPACA · CAMERA ${selected}`) : 'SYNTHETIC FIXTURE');
  write('preview-warning', stale ? 'Stale preview · this copy was retrieved earlier.' : '');
  write('preview-reason', failed ? 'The local preview image is unavailable.'
    : state === 'available' && !show ? messages.expired
    : readErrors[reading?.error] || messages[state] || (native && !numbers.length
      ? 'No supported S30 Pro camera interface was advertised.'
      : eligible
      ? 'Read the existing exposure buffer for the selected camera.'
      : native && !preview.interfaces.find(item => item.number === selected)?.qualified
      ? 'This camera needs a supervised First Light qualification.'
      : 'Connect this camera to read its existing exposure.'));
  write('preview-kind', show ? (real ? reading.kind==='acquisition'?'New exposure · native Alpaca':'Existing exposure · native Alpaca' : 'Exposure · synthetic fixture') : 'Existing exposure unavailable');
  write('preview-camera', show ? `${cameraName(reading.number)} · ${reading.width} × ${reading.height}` : '');
  write('preview-freshness', stale ? 'STALE' : show ? 'CAPTURE TIME UNKNOWN' : 'UNAVAILABLE');
  write('preview-time', show ? `Retrieved ${age}s ago · capture time unknown`
    : state === 'unsupported' && reading.error_number ? `Alpaca ErrorNumber ${reading.error_number}` : '');
  if(show&&reading.kind==='acquisition'&&reading.statistics){
    const s=reading.statistics;
    write('preview-time',`Retrieved ${age}s ago · capture time unknown · ${s.pixels} pixels · min ${s.minimum}, max ${s.maximum}, mean ${s.mean.toFixed(2)}, σ ${s.stddev.toFixed(2)} · ${reading.display_transform} · original ${reading.original_preserved?'saved':'not saved'}`);
  }
}

// Local history reuses the same image element. It never sends a device action.
let savedCapture=null,savedFailure='',historyGeneration=0,historyController=null,probe=null,selectionGeneration=0;
export const historyActive=()=>savedCapture!==null;
function captureNode(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
function asset(id,kind){return `/api/captures/v1/${id}/${kind}`;}
function captureTime(value){
 const stamp=new Date(value);return Number.isFinite(stamp.getTime())?stamp.toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'time not recorded';
}
function captureSummary(item){
 const origin=item.source==='native_alpaca'?'Real hardware capture':item.source==='synthetic_fixture'?'Synthetic fixture':'Source not recorded';
 const stamp=item.captured_at?`Captured ${captureTime(item.captured_at)} (local time)`:item.received_at?`Received ${captureTime(item.received_at)} (local time) · capture time unknown`:`Saved ${captureTime(item.saved_at)} (local time) · capture time unknown`;
 return `${origin} · ${stamp} · ${item.width} × ${item.height} · ${item.element==='<H'?'16-bit unsigned':item.element}${item.requested_exposure_seconds!==null&&item.requested_exposure_seconds!==undefined?' · requested '+item.requested_exposure_seconds+' s':''}${item.gain!==null&&item.gain!==undefined?' · gain '+item.gain:''}${item.display_transform?' · '+item.display_transform:''}`;
}
export function paintSavedCapture(){
 if(!savedCapture)return false;
 const item=savedCapture,img=$('preview'),synthetic=item.source==='synthetic_fixture',known=item.source==='native_alpaca';
 document.body.dataset.previewSource='saved';$('saved-capture-context').hidden=false;$('preview-tools').hidden=true;$('preview-readiness').hidden=true;
 write('saved-capture-label',`${item.camera_name} · saved capture`);write('saved-capture-details',captureSummary(item));
 write('saved-capture-error',savedFailure||item.metadata_warning||'Original verified. FITS is exported locally; PNG is a stretched preview.');
 for(const [id,kind,enabled] of [['saved-capture-fits','fits',item.fits_available],['saved-capture-original','original',item.original_available],['saved-capture-png','preview',item.preview_available],['saved-capture-metadata','metadata',true]]){
  $(id).hidden=!enabled;$(id).href=asset(item.id,kind);$(id).download=`Asterielle-${item.id}.${kind==='preview'?'preview.png':kind==='original'?'pixels':kind==='metadata'?'json':'fits'}`;
 }
 const url=asset(item.id,'preview');if(img.getAttribute('src')!==url)img.setAttribute('src',url);
 img.hidden=false;img.alt=`Saved ${synthetic?'synthetic':'hardware or unrecorded-source'} capture · Camera ${item.camera}`;
 img.parentElement.hidden=false;img.parentElement.classList.remove('unavailable');$('preview-empty').hidden=true;$('preview-warning').hidden=true;
 document.querySelector('.watermark').hidden=known;document.querySelector('.watermark').textContent=synthetic?'SYNTHETIC SAVED IMAGE · NOT FROM A TELESCOPE':'SAVED IMAGE · SOURCE NOT RECORDED';
 write('preview-title','Saved photograph');write('preview-provenance',synthetic?'SAVED · SYNTHETIC':known?'SAVED · HARDWARE':'SAVED · SOURCE UNKNOWN');
 write('preview-kind','Saved capture · not the current camera buffer');write('preview-camera',`Camera ${item.camera} · ${item.width} × ${item.height}`);write('preview-freshness','HISTORICAL');
 write('preview-time',`Historical image${item.captured_at?'':' · capture time unknown'} · contrast-stretched PNG preview. Original sensor pixels unchanged.`);
 write('dashboard-footer-source',`Saved ${known?'hardware':synthetic?'synthetic':'unknown-source'} image. Telescope controls still follow the selected operating mode; this is not a current camera buffer.`);
 return true;
}
export function leaveSavedCapture(){
 selectionGeneration++;if(probe){probe.onload=null;probe.onerror=null;probe.removeAttribute('src');probe=null;}
 savedCapture=null;savedFailure='';delete document.body.dataset.previewSource;
 $('saved-capture-context').hidden=true;document.querySelector('.watermark').textContent='SIMULATED IMAGE · NOT FROM A TELESCOPE';
 document.dispatchEvent(new Event('openseestar:preview-mode'));
}
function openSavedCapture(item){
 const generation=++selectionGeneration;
 if(probe){probe.onload=null;probe.onerror=null;probe.removeAttribute('src');}
 probe=new Image();write('capture-history-status','Checking the original and opening its local preview…');
 probe.onload=()=>{
  if(generation!==selectionGeneration)return;
  savedCapture=item;savedFailure='';$('capture-library').hidden=true;$('capture-history-toggle').setAttribute('aria-expanded','false');
  paintSavedCapture();$('preview').closest('.preview-panel').scrollIntoView({block:'start'});
 };
 probe.onerror=()=>{
  if(generation!==selectionGeneration)return;
  savedFailure='This saved capture could not be verified or opened. Files and the previous valid preview are preserved.';
  write('capture-history-status',savedFailure);if(savedCapture)paintSavedCapture();
 };
 probe.src=asset(item.id,'preview');
}
async function refreshCaptures(){
 const generation=++historyGeneration;historyController?.abort();const controller=new AbortController();historyController=controller;
 $('capture-history-refresh').disabled=true;write('capture-history-status','Reading local captures…');
 const timer=setTimeout(()=>controller.abort(),10000);
 try{
  const response=await fetch('/api/captures/v1',{cache:'no-store',signal:controller.signal});
  if(response.status===404)throw new Error('Saved capture tools require the updated backend at your next normal restart. Your telescope does not need restarting.');
  if(!response.ok)throw new Error('Local captures are temporarily unavailable. Check storage access; no files were changed.');
  const data=await response.json();if(generation!==historyGeneration)return;
  if(data.schema_version!==1||!Array.isArray(data.captures)||data.captures.length>100)throw new Error('Saved capture list was invalid; existing images are unchanged.');
  const list=$('capture-history-list');list.replaceChildren();
  for(const item of data.captures){
   if(!/^[a-f0-9]{32}$/.test(item.id))continue;
   const row=captureNode('article');row.className='capture-history-item';row.dataset.capture=item.id;
   row.append(captureNode('strong',item.camera_name||'Incomplete capture'),captureNode('p',item.state==='available'?captureSummary(item):item.reason));
   if(item.state==='available'){
    const open=captureNode('button','Open saved preview');open.type='button';open.disabled=!item.preview_available;open.addEventListener('click',()=>openSavedCapture(item));row.append(open);
    if(item.fits_available){const link=captureNode('a','Download FITS');link.className='button';link.dataset.captureDownload='fits';link.href=asset(item.id,'fits');link.download=`Asterielle-${item.id}.fits`;row.append(link);}
    row.append(captureNode('small',`${item.integrity}. FITS is generated locally; PNG is a stretched preview.${item.metadata_warning?' '+item.metadata_warning:''}`));
   }
   list.append(row);
  }
  const free=data.storage?.free_bytes;
  write('capture-history-status',`${data.captures.length} local capture${data.captures.length===1?'':'s'}${data.truncated?' shown · bounded list; more files may exist':''}. No telescope connection required.${typeof free==='number'&&Number.isFinite(free)?' Computer disk: '+(free/1073741824).toFixed(1)+' GiB available (not telescope storage).':''}`);
 }catch(error){if(generation===historyGeneration)write('capture-history-status',error.name==='AbortError'?'Local capture list timed out. Refresh explicitly to try again; saved files are unchanged.':error.message);}
 finally{clearTimeout(timer);if(generation===historyGeneration)$('capture-history-refresh').disabled=false;}
}
export function installCaptureHistory(){
 $('capture-history-toggle').addEventListener('click',()=>{const open=$('capture-library').hidden;$('capture-library').hidden=!open;$('capture-history-toggle').setAttribute('aria-expanded',String(open));if(open)refreshCaptures();});
 $('capture-history-refresh').addEventListener('click',refreshCaptures);$('saved-capture-return').addEventListener('click',leaveSavedCapture);
 document.addEventListener('openseestar:open-capture-history',()=>{$('capture-library').hidden=false;if(document.body.dataset.mode==='live')placeExistingPreview(true);$('capture-history-toggle').setAttribute('aria-expanded','true');refreshCaptures();$('capture-library').scrollIntoView({block:'start'});});
 for(const [id,kind] of [['saved-capture-fits','fits'],['saved-capture-original','original'],['saved-capture-png','preview'],['saved-capture-metadata','metadata']])$(id).dataset.captureDownload=kind;
 document.addEventListener('click',event=>{const link=event.target.closest('a[data-capture-download]');if(link){event.preventDefault();downloadCapture(link);}});
}

function downloadCapture(link){return downloadCaptureFile(link,message=>{write('capture-history-status',message);if(savedCapture)write('saved-capture-error',message);});}

let downloadPending=false;
export async function downloadCaptureFile(link,status){
 if(downloadPending){status('A local download is already being prepared. Wait for it to finish.');return;}
 const url=new URL(link.href,location.href),kind=link.dataset.captureDownload;
 const sessionFile=/^\/api\/imaging\/sessions\/v1\/[a-f0-9]{32}\/(fits|preview|metadata|original\/[a-f0-9]{32})$/.test(url.pathname);
 if(url.origin!==location.origin||!sessionFile&&!/^\/api\/captures\/v1\/[a-f0-9]{32}\/(fits|original|preview|metadata)$/.test(url.pathname))return;
 downloadPending=true;status('Waiting for saved-image preparations…');
 return withSavedImageRead(async()=>{const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
 const limit=kind==='metadata'?(sessionFile?262144:16384):kind==='preview'?2*1024*1024:sessionFile?9_000_000*18+262144:kind==='original'?32*1024*1024:32*1024*1024+5760;
 const media=kind==='fits'||sessionFile&&kind==='original'?'application/fits':kind==='preview'?'image/png':kind==='metadata'?'application/json; charset=utf-8':'application/octet-stream';
 let reader;
 try{
  status('Preparing verified local download…');
  if(url.search&&(!sessionFile||!/^\?product=[a-f0-9]{32}$/.test(url.search)))throw new Error();
  const response=await fetch(url.pathname+url.search,{cache:'no-store',signal:controller.signal});
  if(!response.ok||response.headers.get('Content-Type')!==media)throw new Error();
  const expected=Number(response.headers.get('Content-Length'));
  if(!Number.isInteger(expected)||expected<=0||expected>limit)throw new Error();
  reader=response.body.getReader();const parts=[];let total=0;
  while(true){const {done,value}=await reader.read();if(done)break;total+=value.length;if(total>limit)throw new Error();parts.push(value);}
  if(total!==expected)throw new Error();
  const blob=new Blob(parts,{type:media});
  const first=new Uint8Array(await blob.slice(0,8).arrayBuffer());
  if((kind==='fits'||sessionFile&&kind==='original')&&(String.fromCharCode(...first)!=='SIMPLE  '||total%2880!==0)||kind==='preview'&&first.join(',')!=='137,80,78,71,13,10,26,10')throw new Error();
  const object=URL.createObjectURL(blob),download=document.createElement('a');download.href=object;download.download=link.download;download.click();
  setTimeout(()=>URL.revokeObjectURL(object),1000);
  status(sessionFile?'Download ready. Originals are unchanged; stacked FITS is linear and PNG is a display stretch.':'Download ready. FITS/original pixels are unchanged; PNG is a display preview.');
 }catch{if(reader)try{await reader.cancel();}catch{}status('Download could not be verified. Check capture integrity, storage access or connectivity; files and the current preview are unchanged.');}
 finally{clearTimeout(timer);controller.abort();downloadPending=false;}
 });
}


const imageStates = {
  unverified: 'Image availability has not been checked.',
  checking: 'Checking this camera…',
  ready: 'A completed exposure is available.',
  no_frame: 'No completed exposure is available.',
  disconnected: 'Camera disconnected. Connect it before checking for an image.',
  camera_busy: 'Camera busy. Wait for it to become idle.',
  unsupported: 'Image status is unsupported by this driver.',
  stale: 'Image status is stale. Check it again before a transfer.',
  cancelled: 'Image-status check cancelled.',
  error: 'Image status is temporarily unavailable.',
};

function paintReadiness(preview, number, busy, elapsed) {
  const native = preview.source === 'native_alpaca';
  $('preview-readiness').hidden = !native;
  $('preview-status-check').hidden = !native;
  const row = preview.status?.find(item => item.number === number);
  $('preview-status-check').disabled = busy || !row;
  if (!native) return;
  const age = row?.age_seconds === null || row?.age_seconds === undefined ? null : row.age_seconds + elapsed;
  const state = age !== null && age >= 30 && row?.state !== 'checking' ? 'stale' : row?.state || 'unverified';
  const connection = row?.connected === true ? 'Connected' : row?.connected === false ? 'Disconnected' : 'Connection not checked';
  const timestamp = row?.received_at ? ` · checked ${Math.floor(age)}s ago · native Alpaca` : '';
  const capture=number===preview.acquisition?.camera?preview.acquisition.report:null;
  const captured=!!capture?.final_state_verified&&!!capture.received_at;
  write('preview-camera-status', captured?`${cameraName(number)} · Exposure retrieved. Final camera readback: Idle · ${Math.max(0,Math.floor((Date.now()-Date.parse(capture.received_at))/1000))}s ago. This is a past readback, not a current activity check.`:`${cameraName(number)} · ${connection}. ${imageStates[state] || imageStates.error}${timestamp}`);
  write('preview-qualification-status', captured?'This photograph passed pixel and final-state checks. Future existing-image reads remain separately gated.':row?.qualification_pending
    ? 'Transfer and final readbacks passed. Confirm your physical observation to finish qualification.'
    : row?.qualified ? 'Existing-image reading qualified for this camera.'
    : 'Existing-image reading awaits supervised qualification.');
  const key = `${number}:${row?.qualification_enabled}`;
  if ($('preview-qualification-plan').dataset.camera !== key) {
    $('preview-plan-reviewed').checked = false;
    $('preview-supervised').checked = false;
    $('preview-physical-normal').checked = false;
    $('preview-qualification-plan').open = false;
    $('preview-qualification-plan').dataset.camera = key;
    $('preview-plan-paths').replaceChildren(...(row?.plan || []).map(item => {
      const li = document.createElement('li');
      li.textContent = `${item.method} ${item.path}`;
      return li;
    }));
  }
  $('preview-qualification-plan').hidden = !row?.qualification_enabled;
  $('preview-qualify').disabled = busy || state !== 'ready' || !row?.can_qualify
    || !$('preview-plan-reviewed').checked || !$('preview-supervised').checked;
  $('preview-qualification-review').hidden = !row?.qualification_pending;
  $('preview-accept-qualification').disabled = busy || !row?.qualification_pending || !$('preview-physical-normal').checked;
  const report = row?.qualification_report;
  $('preview-qualification-result').hidden = !report;
  $('preview-transfer-diagnostics').hidden = !report;
  write('preview-transfer-report', report ? JSON.stringify(report, null, 2) : '');
  write('preview-qualification-result', report?.final_state_verified
    ? `One image received. Independent mount and camera readbacks matched. ${report.request_count} requests.`
    : report ? 'Qualification stopped. Review the detailed result before another authorized session.' : '');
}

function acquisitionError(report){
 const text={insufficient_local_storage:'There is not enough free computer storage for a bounded capture. No exposure was sent.',local_storage_unavailable:'Computer storage is unavailable or unsafe. No exposure was sent.',local_save_failed:'The image could not be saved completely. Existing captures are preserved; check computer storage.',existing_buffer_requires_review:'A completed image already exists. Review that image before creating another.',settings_change_requires_separate_authorization:'These settings differ from the camera. This qualification leaves gain, binning and frame settings unchanged.',current_capabilities_reject_settings:'The current camera does not accept these proposed settings.',camera_not_idle_or_disconnected:'The camera is disconnected or busy.',completion_timeout:'The camera did not report a completed image within this attempt.',timeout:'The camera response timed out.',unsupported_format:'The camera returned an image format that this reader does not support.',malformed_image:'The image data was incomplete or malformed.',image_geometry_changed:'The returned image dimensions differ from the requested frame.',ownership_lost:'Camera ownership changed; the result was not published.',cancelled:'The request was cancelled. This does not stop a hardware exposure.',post_state_changed:'Final equipment checks differed from the baseline; inspect the device.'};
 return `${text[report.error]||'The acquisition could not complete.'} ${report.original_preserved?'Original pixels are saved; existing captures remain available. ':''}${report.recovery?'Inspect the camera before another attempt. No automatic cleanup or retry was sent.':'No automatic retry was sent.'}`;
}

export function captureStatus(report){
 const colour=report.state==='complete'?(report.colour_preview===true?' RGB display prepared; verify the actual subject colours.':report.colour_preview===false?' Colour layout unverified; this does not pass colour qualification.':''):'';
 return ({storage_check:'Checking local storage…',checking:'Checking camera and mount…',starting:'Starting your exposure…',exposing:'Waiting for the camera…',transferring:'Receiving the image…',validating:'Validating pixels and preparing the preview…',saving:'Saving the original pixels…',complete:'Photograph received. Original pixels saved; open Saved captures for previews and FITS export.',inconclusive_constant_pixels:'Image received, but all pixels are identical. First Light is inconclusive.'}[report.state]||acquisitionError(report))+colour;
}

// Reuse the same presentation boundary for existing camera buffers and saved products.
const viewContext={preview:['preview-warning','preview-freshness','preview-kind','preview-camera','saved-capture-label','saved-capture-details'],
 'imaging-preview':['imaging-preview-watermark','imaging-saved-label','imaging-saved-details'],
 'sessions-image':['sessions-product-warning','sessions-source-note','sessions-product-label','sessions-product-status'],
 'display-image':['display-session-status','display-status','display-kind','sessions-source-note']};
for(const image of document.querySelectorAll('#preview,#imaging-preview,#sessions-image,#display-image')){
 const nodes=(viewContext[image.id]||[]).map(id=>document.getElementById(id)).filter(Boolean);
 installImageView(image,{contextNodes:nodes,context:()=>[image.alt,...nodes.filter(n=>!n.closest('[hidden]')).map(n=>n.textContent.trim())].filter(Boolean).join(' · ').slice(0,1200)});
}

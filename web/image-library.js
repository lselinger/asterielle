// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {imageProvenance} from '/picture-sources.js';
import {cameraLabel} from '/observatory-preferences.js';
import {withSavedImageRead} from '/existing-preview.js';
/* Inventory presentation only. Reuse verified preview GETs, never processing actions. */
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
const id=v=>typeof v==='string'&&/^[a-f0-9]{32}$/.test(v);
export function retainedReport(s){return s.product?.processing||(s.product_current&&s.processing?.sha256===s.product?.sha256?s.processing:null);}
function provenance(s,kind){
 const sources=kind==='capture'?[s.source]:s.input_sources||[];
 if(s.source==='synthetic_fixture'||sources.includes('synthetic_fixture'))return sources.some(v=>v!=='synthetic_fixture')?'MIXED INPUTS · INCLUDES SYNTHETIC':imageProvenance('synthetic_fixture').label;
 return sources.length&&sources.every(v=>v==='native_alpaca')?imageProvenance('alpaca').label:'SOURCE NOT FULLY RECORDED';
}
function dateLabel(item,kind){
 const value=kind==='session'?item.created_at:item.captured_at||item.received_at||item.saved_at;
 if(!value||!Number.isFinite(Date.parse(value)))return '';
 return `${kind==='session'?'Session created':item.captured_at?'Captured':item.received_at?'Received · capture time unknown':'Saved · capture time unknown'} ${new Date(value).toLocaleString(undefined,{timeZoneName:'short'})}`;
}
export async function savedPreviewBlob(url,{native=false}={}){
 const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(10000)});
 if(!response.ok||!response.headers.get('Content-Type')?.startsWith('image/png'))throw Error('Preview unavailable');
 const limit=(native?32:8)*1024*1024;if(Number(response.headers.get('Content-Length'))>limit)throw Error('Preview too large');
 const reader=response.body.getReader(),chunks=[];let size=0;
 try{while(true){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>limit)throw Error('Preview too large');chunks.push(value);}}finally{await reader.cancel();}
 const blob=new Blob(chunks,{type:'image/png'}),magic=new Uint8Array(await blob.slice(0,8).arrayBuffer());
 if(String(magic)!=='137,80,78,71,13,10,26,10')throw Error('Invalid PNG');return blob;
}
export function imageGallery(host,{kind,onOpen}){
 if(!host)return {render(){}};
 host.classList.add('image-library');
 const grid=el('div','library-grid'),note=el('p','small library-page-note'),nav=el('nav','library-pages'),prev=el('button','','Previous page'),next=el('button','','Next page');
 nav.setAttribute('aria-label',kind==='session'?'Session gallery pages':'Exposure gallery pages');prev.type=next.type='button';nav.append(prev,note,next);host.replaceChildren(grid,nav);
 let items=[],fresh=true,page=0,layout='',rows=new Map();
 const observer=new IntersectionObserver(entries=>{for(const e of entries)if(e.isIntersecting){const row=rows.get(e.target.dataset.libraryId);if(row&&kind==='capture'&&row.attempted!==row.key)load(row);}}, {rootMargin:'0px'});
 function clear(row){observer.unobserve(row.card);row.generation++;if(row.url)URL.revokeObjectURL(row.url);row.url=null;}
 function load(row){
  if(row.pending||!row.preview||document.hidden||document.body.dataset.task!=='images')return;
  const key=row.key,generation=++row.generation,url=row.preview;row.pending=true;row.attempted=key;row.load.disabled=true;row.card.setAttribute('aria-busy','true');row.message.textContent='Loading verified display preview…';
  withSavedImageRead(async()=>{
   if(!row.card.isConnected||generation!==row.generation||row.key!==key||document.hidden||document.body.dataset.task!=='images'){if(generation===row.generation){row.attempted='';row.message.textContent=row.url?'Previous loaded preview retained.':'Preview deferred while this view is inactive.';}return;}
   let objectURL;
   try{
    objectURL=URL.createObjectURL(await savedPreviewBlob(url));const probe=new Image();probe.src=objectURL;await probe.decode();
    if(!row.card.isConnected||generation!==row.generation||row.key!==key)return;
    if(row.url)URL.revokeObjectURL(row.url);row.url=objectURL;objectURL=null;row.image.src=row.url;row.image.alt=row.wantedAlt;row.image.hidden=false;row.loadedKey=key;
    row.message.textContent=kind==='capture'?'Monochrome display · verified when loaded. Open rechecks the original.':'Saved product display · existing percentile stretch. FITS unchanged.';
    row.load.textContent='Reload preview';row.load.setAttribute('aria-label','Reload preview for '+row.title.textContent);
   }catch{if(generation===row.generation)row.message.textContent=row.url?'Preview could not be refreshed; previous loaded preview retained.':'Preview unavailable. Files are retained; open details or reload explicitly.';}
   finally{if(objectURL)URL.revokeObjectURL(objectURL);}
  }).finally(()=>{if(generation===row.generation){row.pending=false;row.load.disabled=!row.preview;row.card.setAttribute('aria-busy','false');}});
 }
 function create(item){
  const card=el('article','library-card');card.dataset.libraryId=item.id;
  const title=el('h3'),source=el('p','tag library-source'),date=el('p','small muted'),facts=el('p','small'),state=el('p','small library-state'),figure=el('figure','library-image'),image=el('img','scientific-media'),message=el('figcaption','small'),loadButton=el('button','library-load','Load preview'),open=el('button','',kind==='session'?'Open session':'Open preview & files');
  image.hidden=true;image.decoding='async';message.setAttribute('role','status');loadButton.type=open.type='button';figure.append(image,message);const actions=el('div','library-actions');actions.append(open,loadButton);card.append(figure,source,title,date,facts,state,actions);
  const row={card,title,source,date,facts,state,image,message,load:loadButton,open,preview:null,key:'',loadedKey:'',attempted:'',pending:false,generation:0,url:null,item};
  loadButton.onclick=()=>load(row);open.onclick=()=>onOpen(row.item.id);return row;
 }
 function update(row,item){
  row.item=item;const session=kind==='session',p=session?retainedReport(item):null,available=session?!!item.product:item.state==='available'&&item.preview_available;
  const key=session?`${item.id}/${item.product?.id||''}/${item.product?.sha256||''}`:JSON.stringify([item.id,item.state,item.saved_at,item.original_bytes]);
  if(row.key!==key){row.key=key;row.attempted='';if(row.loadedKey&&row.loadedKey!==key)row.message.textContent='Previous loaded preview · load the current product explicitly.';else row.message.textContent=available?(session?'Load the saved product preview when needed. No registration or stacking is run.':'Preview loads when this card is visible.'):(session?'No processed image yet. Open session for its state and available originals.':item.reason||'Preview unavailable. Check saved-file integrity.');}
  row.preview=available?(session&&id(item.product?.id)?`/api/imaging/sessions/v1/${item.id}/preview?product=${item.product.id}`:!session?`/api/captures/v1/${item.id}/preview`:null):null;
  row.title.textContent=item.target?.name||(session?(Number.isInteger(item.plan?.camera)?`${cameraLabel(item.plan.camera)} session`:'Saved-frame session'):item.camera_name||'Unavailable exposure');
  row.source.textContent=provenance(item,kind);row.date.textContent=dateLabel(item,kind);row.date.hidden=!row.date.textContent;
  if(session){
   const integration=Number.isFinite(p?.actual_integration_seconds)?`${p.actual_integration_seconds} s recorded integration`:Number.isFinite(p?.requested_integration_seconds)?`${p.requested_integration_seconds} s requested integration · measured total unknown`:'';
   row.facts.textContent=`${item.originals} originals · ${item.counts.accepted} accepted · ${item.counts.rejected} rejected${p?' · product: '+p.accepted+' contributing frames':''}${integration?' · '+integration:''}${p?.representation?' · '+p.representation:''}`;
   row.state.textContent=`${fresh?'':'Last known · '}${item.state.replaceAll('_',' ')}${item.product&&!item.product_current?' · retained product, not current':''}${item.needs_attention?' · needs attention':''}${item.counts.unknown?' · unknown outcomes; no automatic retry':''}${item.processing_error?' · processing error; originals retained':''}`;
  }else{
   row.facts.textContent=item.state==='available'?`${item.width} × ${item.height} · ${cameraLabel(item.camera)}${Number.isFinite(item.actual_exposure_seconds)?' · recorded '+item.actual_exposure_seconds+' s':Number.isFinite(item.requested_exposure_seconds)?' · requested '+item.requested_exposure_seconds+' s':''}${item.target?' · intended target association':''}`:item.reason;
   row.state.textContent=(fresh?'':'Last loaded inventory · ')+(item.state==='available'?'Original saved · verified on opening':'Unavailable · review saved record');
  }
  row.wantedAlt=(session?p?.representation||'Representation unrecorded':'Monochrome')+' display preview · '+row.title.textContent+' · '+row.source.textContent;
  if(!row.loadedKey||row.loadedKey===key)row.image.alt=row.wantedAlt;row.card.dataset.preview=String(!!row.preview);
  row.open.disabled=!session&&item.state!=='available';row.open.setAttribute('aria-label',row.open.textContent+' for '+row.title.textContent);
  row.load.hidden=!row.preview;row.load.disabled=row.pending||!row.preview;row.load.setAttribute('aria-label',row.load.textContent+' for '+row.title.textContent);
 }
 function paint(){
  page=Math.min(page,Math.max(0,Math.ceil(items.length/6)-1));const shown=items.slice(page*6,page*6+6),ids=shown.map(i=>i.id).join('/');
  for(const [key,row]of rows)if(!shown.some(i=>i.id===key)){clear(row);rows.delete(key);}
  const cards=shown.map(item=>{let row=rows.get(item.id);if(!row){row=create(item);rows.set(item.id,row);}update(row,item);return row.card;});
  if(layout!==ids||!items.length){layout=ids;grid.replaceChildren(...cards);if(!items.length)grid.append(el('p','library-empty',kind==='session'?'No processing/import groups yet. Browse individual frames under Saved captures, or import originals using processing tools.':'No saved exposures match these filters. Imported FITS lights remain accessible under session tools.'));for(const row of rows.values())observer.observe(row.card);}
  note.textContent=items.length?`${page*6+1}–${Math.min(items.length,page*6+6)} of ${items.length}`:'Nothing saved in this view';prev.disabled=page===0;next.disabled=(page+1)*6>=items.length;nav.hidden=items.length<=6;
 }
 prev.onclick=()=>{page--;paint();(prev.disabled?next:prev).focus();};next.onclick=()=>{page++;paint();(next.disabled?prev:next).focus();};
 return {render(next,{current=true}={}){items=next.filter(i=>id(i.id));fresh=current;paint();}};
}

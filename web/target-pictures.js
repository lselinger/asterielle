// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Personal associations are browser preferences, never catalogue/scientific facts.
import {addSavedPhoto, chooseGalleryPicture, galleryChoicesReady, openPictureStudio,
        photoUrl, refreshGalleryChoices, setGalleryMode} from '/picture-studio.js';
export const PICTURE_KEY='openseestar.target-pictures';
const id=v=>typeof v==='string'&&/^[0-9a-f]{32}$/.test(v),hash=v=>typeof v==='string'&&/^[0-9a-f]{64}$/.test(v);
function valid(state){
 if(state?.schema_version!==1||!state.preferences||typeof state.preferences!=='object'||Array.isArray(state.preferences)||Object.keys(state.preferences).length>200)throw new Error('Unsupported target-picture preferences');
 for(const [key,p]of Object.entries(state.preferences)){
  if(!/^[A-Za-z0-9](?:[A-Za-z0-9:._ -]{0,98}[A-Za-z0-9:._-])?$/.test(key)||!['reference','personal','none'].includes(p?.mode))throw new Error('Invalid target-picture preference');
  if(p.reference_asset!==undefined&&(typeof p.reference_asset!=='string'||!/^[a-z0-9]{3,24}$/.test(p.reference_asset)))throw new Error('Invalid reference choice');
  if(p.personal&&(!['capture','stack'].includes(p.personal.kind)||!id(p.personal.id)||!hash(p.personal.sha256)||typeof p.personal.synthetic!=='boolean'||p.personal.kind==='stack'&&!id(p.personal.product)))throw new Error('Invalid personal-image receipt');
  if(p.mode==='personal'&&!p.personal)throw new Error('Personal image missing its saved receipt');
 }
 return state;
}
export function createPicturePreferences(storage){
 let raw=null,state={schema_version:1,preferences:{}},problem='';
 try{raw=storage.getItem(PICTURE_KEY);if(raw!==null)state=valid(JSON.parse(raw));}catch{problem='Stored picture preferences could not be read; they were preserved. Reload/recover this browser storage before changing pictures.';}
 return {get problem(){return problem;},get(target){return problem?{mode:'unavailable'}:structuredClone(Object.hasOwn(state.preferences,target)?state.preferences[target]:{mode:'reference'});},
  set(target,choice){if(problem)throw new Error(problem);const next=valid({schema_version:1,preferences:{...state.preferences,[target]:choice}});
   if(storage.getItem(PICTURE_KEY)!==raw)throw new Error('Picture preferences changed in another tab; reload before saving.');
   const encoded=JSON.stringify(next);storage.setItem(PICTURE_KEY,encoded);raw=encoded;state=next;return this.get(target);
  }};
}

let installed;
export function catalogueExtent(target){
 const d=target.dimensions;
 if(d?.source!=='OpenNGC')return null;
 const {major_arcmin:major,minor_arcmin:minor,position_angle_degrees:angle}=d;
 if(!Number.isFinite(major)||!Number.isFinite(minor)||major<=0||minor<=0||minor>major||
    (!Number.isFinite(angle)&&major!==minor))return null;
 const figure=document.createElement('figure');figure.className='catalogue-extent';
 const svg=(tag,attrs={})=>{const e=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [key,value] of Object.entries(attrs))e.setAttribute(key,value);return e;};
 const chart=svg('svg',{viewBox:'0 0 184 152',role:'img','aria-label':'Catalogue extent, north up and east left'});
 const label=(x,y,text)=>{const n=svg('text',{x,y,fill:'currentColor','font-size':11});n.textContent=text;return n;};
 chart.append(svg('ellipse',{cx:92,cy:65,rx:48*minor/major,ry:48,
  transform:`rotate(${-(angle??0)} 92 65)`,fill:'none',stroke:'currentColor','stroke-width':1.5}),
  label(88,12,'N'),label(18,69,'E'),
  svg('path',{d:'M68 123v7m0-3h48m0-4v7',fill:'none',stroke:'currentColor'}),
  label(65,146,`${Number((major/2).toPrecision(4))}′`));
 const caption=document.createElement('figcaption');
 caption.textContent=`Catalogue extent · ${major}′ × ${minor}′${Number.isFinite(angle)?` · PA ${angle}°`:''}. Approximate OpenNGC dimensions, north up and east left.`;
 figure.append(chart,caption);return figure;
}

export function installTargetPictures(){
 if(installed)return installed;
 const node=(tag,text)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e;};
 let storage;try{storage=localStorage;}catch{storage={getItem(){throw new Error('Storage unavailable');}};}
 const prefs=createPicturePreferences(storage);
 let selections={},references=[],alternates=[],pictureQueue=Promise.resolve();
 if(!document.querySelector('link[href="/picture-studio.css"]')){
  const stylesheet=node('link');stylesheet.rel='stylesheet';stylesheet.href='/picture-studio.css';
  document.head.append(stylesheet);
 }
 const galleryReady=galleryChoicesReady().then(value=>{selections=value;});
 function selected(target){
  const gallery=chooseGalleryPicture(selections,target),legacy=prefs.get(target);
  return gallery?{...legacy,...gallery}:legacy;
 }
 const hosts=new WeakMap();
 function changed(id){
  for(const host of document.querySelectorAll('[data-private-picture-host]')){
   const receipt=hosts.get(host);
   if(!receipt||id&&receipt.target.id!==id)continue;
   installed[receipt.view](receipt.target,host,receipt.frame);
  }
  decorate();document.dispatchEvent(new CustomEvent('openseestar:picture-changed',{detail:id}));
 }const previews=new Map();
 const releaseGone=()=>{for(const [figure,url]of previews)if(!figure.isConnected){URL.revokeObjectURL(url);previews.delete(figure);}};
 const licences=new Map([
  ['CC-BY-4.0','https://creativecommons.org/licenses/by/4.0/'],
  ['CC-BY-2.0','https://creativecommons.org/licenses/by/2.0/'],
  ['CC-BY-SA-4.0','https://creativecommons.org/licenses/by-sa/4.0/'],
  ['CC-BY-SA-2.0','https://creativecommons.org/licenses/by-sa/2.0/'],
  ['CC0-1.0','https://creativecommons.org/publicdomain/zero/1.0/'],
 ]);
 const validFile=r=>r&&/^\/visual\/targets\/[a-z0-9]+\.jpg$/.test(r.path)&&hash(r.sha256);
 const secureLink=url=>typeof url==='string'&&/^https:\/\//.test(url);
 const validReference=r=>validFile(r)&&/^[a-z0-9]{3,24}$/.test(r.asset_id)&&
  typeof r.target_id==='string'&&licences.get(r.licence)===r.licence_url&&licences.has(r.licence)&&
  secureLink(r.source_url)&&typeof r.credit==='string'&&r.credit.trim()&&
  [r.original_url,r.wavelength_source_url].every(url=>url==null||secureLink(url))&&
  (r.detail==null||validFile(r.detail));
 const primaryByTarget=new Map(), byTarget=new Map();
 const referencesReady=fetch('/target-image-references.json').then(r=>{if(!r.ok)throw new Error();return r.json();}).then(d=>{
  if(d.schema_version!==1||!Array.isArray(d.images)||d.alternates!==undefined&&!Array.isArray(d.alternates))throw new Error('Invalid bundled reference manifest');
  references=d.images.filter(validReference);alternates=(d.alternates||[]).filter(validReference);
  for(const ref of references)if(!primaryByTarget.has(ref.target_id))primaryByTarget.set(ref.target_id,ref);
  for(const ref of [...references,...alternates]){
   if(!byTarget.has(ref.target_id))byTarget.set(ref.target_id,new Map());
   byTarget.get(ref.target_id).set(ref.asset_id,ref);
  }
 }).catch(()=>{});
 const ready=Promise.all([referencesReady,galleryReady]);
 window.addEventListener('storage',event=>{
  if(event.key!=='asterielle.gallery.changed')return;
  refreshGalleryChoices().then(updated=>{if(updated)changed(null);});
 });
 function galleryChanged(id){
  changed(id);
  try{storage.setItem('asterielle.gallery.changed',String(Date.now()));}catch{/* This window already has the update. */}
 }
 const api=async url=>{const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(10000)});if(!r.ok)throw new Error('Saved image unavailable');return r.json();};
 function referenceFor(target){const choice=prefs.get(target).reference_asset;return choice?byTarget.get(target)?.get(choice):primaryByTarget.get(target);}
 function link(text,url){const a=node('a',text);a.href=url;a.target='_blank';a.rel='noopener noreferrer';return a;}
 function picture(target,card=null,expanded=false,choice=null,tile=false){
  const pref=choice||selected(target),ref=pref.ref||referenceFor(target);
  if(pref.mode==='photo'&&!pref.photo)return null;if(pref.mode==='none'||pref.mode==='unavailable'||pref.mode==='reference'&&!ref)return null;
  const figure=node(tile?'span':'figure');figure.className='target-picture';const img=node('img'),caption=node('figcaption');img.classList.add('scientific-media');img.alt=pref.mode==='reference'?'Astronomical reference image':'Explicitly user-associated saved image';img.loading=expanded?'eager':'lazy';img.decoding='async';figure.append(img,caption);
  if(card)img.onload=()=>{if(figure.isConnected)card.classList.add('has-picture');};
  img.onerror=()=>{if(previews.has(figure)){URL.revokeObjectURL(previews.get(figure));previews.delete(figure);}img.hidden=true;if(figure.isConnected)card?.classList.remove('has-picture');caption.textContent='Selected image unavailable; preference retained. No other image substituted.';};
  if(pref.mode==='reference'){
   img.alt='Reference · '+ref.representation;img.src=expanded&&ref.detail?ref.detail.path:ref.path;
   caption.append(document.createTextNode('Reference photograph · '+({'detail':'detail field','related_region':'related region','object_field':'object field'}[ref.field_scope]||'reference field')+' · '+ref.credit+' · '),link('Original source',ref.source_url),document.createTextNode(' · '),link(ref.licence,ref.licence_url));
   if(ref.original_url)caption.append(' · ',link(ref.publisher==='SDSS'?'Sloan Digital Sky Survey':'Photographer’s original',ref.original_url));
   // ESA/Hubble requires the full credit to remain visible. Only the scientific
   // context and integrity details are progressively disclosed, never attribution.
   const details=node('details'),summary=node('summary','Image details');details.append(summary,node('p',ref.representation),node('p','Wavelength / filters: '+(ref.wavelength_context||'Not specified')),node('p','Field scope: '+(ref.field_scope||'Unknown')),node('p','SHA-256: '+ref.sha256));if(ref.changes)details.append(node('p',ref.changes));
   if(ref.field?.framing_warning)details.append(node('p',ref.field.framing_warning));
   if(ref.field?.span_arcmin)details.append(node('p','Image field · '+ref.field.span_arcmin.map(a=>a.toFixed(2)+'′').join(' × ')));
   if(ref.wavelength_source_url)details.append(link('Original wavelength evidence',ref.wavelength_source_url));caption.append(details);
   if(!expanded){
    const expand=node('button','View larger');expand.type='button';expand.className='reference-expand';
    expand.onclick=()=>openReference(target,ref.title||img.alt,null,pref);
    caption.append(expand);
   }
  }else if(pref.mode==='photo'&&!pref.photo.receipt){
   const imported=pref.photo,details=imported.fields;
   img.src=photoUrl(imported.id,expanded?'image':'thumb',imported.sha256);
   img.alt=details.title||'Personal imported photograph';
   caption.append(node('strong',details.title||'Personal photograph'));
   for(const [key,label] of [['photographer','Photographer'],['equipment','Equipment'],['integration','Integration'],['attribution','Attribution'],['description','']]){
    if(details[key])caption.append(node('p',(label?label+' · ':'')+details[key]));
   }
   if(!expanded){
    const expand=node('button','View larger');expand.type='button';expand.className='reference-expand';
    expand.onclick=()=>openReference(target,img.alt,null,pref);
    caption.append(expand);
   }
  }else{
   const p=pref.photo?.receipt||pref.personal;caption.textContent=(p.synthetic?'SYNTHETIC SAVED IMAGE':'Your saved image')+' · association chosen by you; not a catalogue identity claim.';
   if(pref.photo?.fields?.title)caption.prepend(node('strong',pref.photo.fields.title+' · '));
   if(pref.photo)for(const value of Object.values(pref.photo.fields).filter(value=>value!==pref.photo.fields.title))caption.append(node('p',value));
   if(!expanded){
    const expand=node('button','View larger');expand.type='button';expand.className='reference-expand';
    expand.onclick=()=>openReference(target,pref.photo?.fields?.title||'Your saved image',null,pref);caption.append(' ',expand);
   }
   const url=p.kind==='capture'?`/api/captures/v1/${p.id}/preview`:`/api/imaging/sessions/v1/${p.id}/preview?product=${p.product}`;
   // Existing stack preview endpoints may verify a large FITS product. Serialize
   // saved-image loads and skip removed views rather than fan out on a target page.
   pictureQueue=pictureQueue.then(async()=>{
    if(!figure.isConnected)return;
    const m=await api(p.kind==='capture'?`/api/captures/v1/${p.id}/metadata`:`/api/imaging/sessions/v1/${p.id}/metadata`);
    const receipt=p.kind==='capture'?m.sha256:m.product?.id===p.product?m.product.sha256:null;
    if(receipt!==p.sha256)throw new Error('Saved image receipt changed');if(!figure.isConnected)return;
    // Revalidate through the existing preview endpoint on every explicit load.
    // A decoded <img> cache can otherwise hide a missing/corrupt original in
    // the same page, even with the server's no-store response header.
    const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(10000)});
    if(!response.ok||!response.headers.get('Content-Type')?.startsWith('image/png'))throw new Error('Saved preview unavailable');
    const blob=await response.blob();if(blob.size>8*1024*1024)throw new Error('Saved preview exceeds display limit');
    if(!figure.isConnected)return;const objectURL=URL.createObjectURL(blob);previews.set(figure,objectURL);img.loading='eager';img.dataset.sourceUrl=url;img.src=objectURL;
    let timer;try{await Promise.race([img.decode(),new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('Preview wait expired')),10000);})]);}finally{clearTimeout(timer);}
   }).catch(()=>img.onerror());
  }
  return figure;
 }
 const dialog=node('dialog');dialog.className='target-picture-dialog';dialog.setAttribute('aria-labelledby','picture-dialog-title');document.body.append(dialog);
 const viewer=node('dialog');viewer.className='target-picture-dialog studio-photo-viewer';
 viewer.setAttribute('aria-labelledby','picture-viewer-title');document.body.append(viewer);
 viewer.addEventListener('close',()=>{viewer.replaceChildren();releaseGone();});
 function openReference(target,name,photo=null,choice=null){
  const image=picture(target,null,true,photo?{mode:'photo',photo}:choice);
  if(!image)return;
  const title=node('h2',name);title.id='picture-viewer-title';
  const close=node('button','Done');close.type='button';close.onclick=()=>viewer.close();
  viewer.replaceChildren(title,close,image);
  if(!viewer.open)viewer.showModal();
 }
 function openChoices(target,coordinates){
  dialog.replaceChildren();const title=node('h2','Image for '+target.name);title.id='picture-dialog-title';dialog.append(title,node('p',target.id+' · '+coordinates));
  const close=node('button','Done');close.type='button';close.onclick=()=>dialog.close();dialog.append(close);controls(target,dialog);dialog.querySelector('details').open=true;if(!dialog.open)dialog.showModal();
 }
 function decorate(){releaseGone();for(const card of document.querySelectorAll('.target-card')){
  card.querySelector('.target-picture')?.remove();card.classList.remove('has-picture');
  releaseGone();const p=picture(card.dataset.targetId,card);if(p)card.prepend(p);
  if(!card.querySelector('.change-target-picture')){
   const b=node('button','Change image');b.type='button';b.className='change-target-picture';b.setAttribute('aria-label','Change image for '+card.querySelector('h3').textContent);
   b.onclick=()=>openChoices({id:card.dataset.targetId,name:card.querySelector('h3').textContent},card.querySelector('.coordinates').textContent);card.querySelector('.target-actions').append(b);
  }
 }}
 function controls(target,parent=document.getElementById('identity-review')){
 if(parent.hidden)return;parent.dataset.pictureTarget=target.id;parent.querySelector('.target-picture-tools')?.remove();parent.querySelector('.catalogue-extent')?.remove();
  const section=node('details');section.className='target-picture-tools';section.append(node('summary','Picture options'));
  const view=node('div'),status=node('p'),buttons=node('div');status.setAttribute('role','status');buttons.className='button-row';let previousPersonal,pictureRevision=0;
  const repaint=()=>{view.replaceChildren();releaseGone();const p=picture(target.id);if(p)view.append(p);if(previousPersonal)previousPersonal.disabled=!prefs.get(target.id).personal||!!prefs.problem;status.textContent=prefs.problem||(selected(target.id).mode==='none'?'No picture selected.':prefs.get(target.id).mode==='reference'&&!referenceFor(target.id)?prefs.get(target.id).reference_asset?'Selected reference unavailable; preference retained. Restore the default reference or choose another image.':'No licensed reference is bundled for this identity.':'Picture choices and uploaded photos stay private. No scientific files are modified.');};
  async function save(mode,personal,referenceAsset,expectedRevision=pictureRevision){if(expectedRevision!==pictureRevision||!section.isConnected||parent.dataset.pictureTarget!==target.id)return;pictureRevision++;const revision=pictureRevision;try{
   if(mode==='personal'&&personal){await addSavedPhoto(target.id,personal);galleryChanged(target.id);}
   else if(mode!=='personal')await setGalleryMode(target.id,mode);
   if(revision!==pictureRevision||!section.isConnected||parent.dataset.pictureTarget!==target.id)return;
   const prior=prefs.get(target.id);prefs.set(target.id,{mode,...(referenceAsset?{reference_asset:referenceAsset}:{}),...(personal||prior.personal?{personal:personal||prior.personal}:{})});repaint();galleryChanged(target.id);}catch(e){status.textContent=e.message+' Previous preference was retained.';}}
  const button=(text,action,disabled=false)=>{const b=node('button',text);b.type='button';b.disabled=disabled||!!prefs.problem;b.onclick=action;buttons.append(b);return b;};
  button('Picture Studio',()=>openPictureStudio(target,{
   changed:()=>{repaint();galleryChanged(target.id);},
   view:(photo,name)=>openReference(target.id,name,photo),
   legacy:prefs.get(target.id).personal,legacySelected:prefs.get(target.id).mode==='personal',
   onRestore:()=>{const prior=prefs.get(target.id);prefs.set(target.id,{mode:'reference',...(prior.personal?{personal:prior.personal}:{})});},
  }));
  button('Restore reference image',()=>save('reference'),!references.some(r=>r.target_id===target.id));
  for(const ref of alternates.filter(r=>r.target_id===target.id))button('Use detail reference · '+ref.title,()=>save('reference',null,ref.asset_id));
  button('No image',()=>save('none'));
  previousPersonal=button('Use previous personal image',()=>save('personal',prefs.get(target.id).personal),!prefs.get(target.id).personal);
  const picker=node('div');picker.hidden=true;const label=node('label','Choose an existing saved image for this identity'),select=node('select');select.id=parent===dialog?'dialog-picture-source':'target-picture-source';label.append(select);picker.append(label);
  const associate=node('button','Use selected saved image');associate.type='button';associate.id=parent===dialog?'dialog-picture-associate':'target-picture-associate';picker.append(associate);let choices=[];
  associate.onclick=async()=>{const choice=choices[Number(select.value)];if(!choice)return;const revision=pictureRevision;associate.disabled=true;try{
   if(choice.kind==='capture'){const metadata=await api(`/api/captures/v1/${choice.id}/metadata`);choice.sha256=metadata.sha256;}
   await save('personal',choice,null,revision);
  }catch{status.textContent='Saved image unavailable; previous preference retained.';}finally{associate.disabled=false;}};
  button('Choose saved capture or stack',async()=>{status.textContent='Reading saved images only; no acquisition.';
   try{const results=await Promise.allSettled([api('/api/captures/v1'),api('/api/imaging/sessions/v1')]);if(parent.dataset.pictureTarget!==target.id)return;
    choices=[];select.replaceChildren();
    const add=(choice,text)=>{const option=new Option(text,String(choices.length));choices.push(choice);select.append(option);};
    for(const c of results[0].status==='fulfilled'?results[0].value.captures:[])if(c.state==='available'&&c.preview_available)add({kind:'capture',id:c.id,sha256:'',synthetic:c.source==='synthetic_fixture'},`Capture ${c.id.slice(0,8)} · camera ${c.camera} · ${c.source==='synthetic_fixture'?'synthetic':c.source==='native_alpaca'?'recorded telescope':'source unrecorded'}`);
    for(const s of results[1].status==='fulfilled'?results[1].value.sessions:[])if(s.product)add({kind:'stack',id:s.id,product:s.product.id,sha256:s.product.sha256,synthetic:s.source==='synthetic_fixture'||s.input_sources?.includes('synthetic_fixture')||false},`Stack ${s.id.slice(0,8)} · ${s.product.processing?.accepted??'?'} contributing frames · ${s.input_sources?.includes('synthetic_fixture')?'synthetic':'saved inputs'}`);
    picker.hidden=false;associate.disabled=!choices.length;status.textContent=choices.length?'Select deliberately: filenames and sky positions are not used to infer an association.':'No available saved images. Use Picture Studio to import a JPEG or PNG.';
   }catch{status.textContent='Saved image inventory unavailable; preferences preserved.';}
  });
  const extent=catalogueExtent(target);if(extent)parent.append(extent);
  section.append(node('p','Use Picture Studio for private imports and your personal gallery. Existing captures, stacks and reference photographs remain separate.'),view,buttons,picker,status);parent.append(section);repaint();
 }
 const browsed=new Map();

 function choices(target) {
  const prior=prefs.get(target);
  const current=selected(target);
  if(['none','unavailable'].includes(current.mode))return [];
  const reference=current.ref||referenceFor(target);
  const first=current.mode==='reference'?reference&&{...current,ref:reference}:current;
  if(!first)return [];
  const refs=[...(byTarget.get(target)?.values()||[])].map(ref=>({mode:'reference',ref}));
  const photos=(selections[target]?.photos||[]).map(photo=>({mode:'photo',photo}));
  const legacy=prior.personal&&!photos.some(({photo})=>photo.receipt?.sha256===prior.personal.sha256)
   ?[{mode:'personal',personal:prior.personal}]:[];
  return [first,...[...refs,...photos,...legacy].filter(choice=>choiceId(choice)!==choiceId(first))];
 }
 function choiceId(choice){
  return choice.ref?'reference:'+choice.ref.asset_id:choice.photo?'photo:'+choice.photo.id:'personal:'+choice.personal?.sha256;
 }

 function attribution(choice){
  if(choice.ref)return link(choice.ref.credit,choice.ref.source_url);
  const receipt=choice.photo?.receipt||choice.personal,fields=choice.photo?.fields;
  const label=receipt?(receipt.synthetic?'Simulated saved image':'Saved '+receipt.kind):'Personal photograph';
  return node('span',[label,fields?.photographer,fields?.attribution].filter(Boolean).join(' · '));
 }

 async function browse(target,host,view,frame){
  const previous=hosts.get(host);
  const binding={target,view,frame};
  hosts.set(host,binding);host.dataset.privatePictureHost='';
  await ready;
  if(!host.isConnected||hosts.get(host)!==binding)return;

  const key='asterielle.gallery.browse.'+view+':'+target.id;
  const available=choices(target.id);
  const saved=selections[target.id], legacy=prefs.get(target.id);
  const preference=JSON.stringify([saved?.mode,saved?.preferred,legacy.mode,legacy.reference_asset,legacy.personal?.sha256]);
  let manual=browsed.get(key);
  if(!manual)try{manual=JSON.parse(sessionStorage.getItem(key));}catch{/* In-memory browsing still works. */}
  let index=manual?.preference===preference?available.findIndex(choice=>choiceId(choice)===manual.id):0;
  if(index<0)index=0;
  let gesture=null,ignoreClickUntil=0;
  const placeholder=view==='tile'?(previous?.placeholder||[...host.childNodes]):[];
  binding.placeholder=placeholder;
  const controls=node('div');controls.className='target-photo-controls';
  let hideControls;
  function revealControls(){
   controls.classList.add('is-visible');
   clearTimeout(hideControls);
   hideControls=setTimeout(()=>controls.classList.remove('is-visible'),1500);
  }
  const position=node('span');position.className='target-photo-position';position.setAttribute('aria-live','polite');
  const arrow=(label,symbol,direction)=>{
   const button=node('button',symbol);button.type='button';button.setAttribute('aria-label',label);
   button.onclick=event=>{if(event.detail>0)revealControls();step(direction);};
   return button;
  };
  const back=arrow('Previous photograph','‹',-1),next=arrow('Next photograph','›',1);
  controls.append(back,next,position);

  function step(direction){
   index=(index+direction+available.length)%available.length;
   const position={id:choiceId(available[index]),preference};
   browsed.set(key,position);
   try{sessionStorage.setItem(key,JSON.stringify(position));}catch{/* In-memory browsing still works. */}
   paint();
  }
  function gestures(stage){
   stage.classList.add('target-photo-swipe');
   stage.onpointerdown=event=>{
    if(!['touch','pen'].includes(event.pointerType)||!event.isPrimary||event.target.closest('.target-photo-controls'))return;
    gesture={id:event.pointerId,x:event.clientX,y:event.clientY};
   };
   stage.onpointercancel=()=>{gesture=null;};
   stage.onpointerup=event=>{
    if(gesture?.id!==event.pointerId)return;
    const dx=event.clientX-gesture.x,dy=event.clientY-gesture.y;
    gesture=null;
    if(Math.abs(dx)<35||Math.abs(dx)<1.5*Math.abs(dy))return;
    ignoreClickUntil=performance.now()+500;
    step(dx<0?1:-1);
   };
  }
  const owner=frame||host;
  previous?.events?.abort();
  const events=new AbortController();binding.events=events;
  events.signal.addEventListener('abort',()=>clearTimeout(hideControls),{once:true});
  function photoActivity(event){
   if(available.length>1&&event.target.closest('.target-photo-swipe,.target-photo-controls'))revealControls();
  }
  owner.addEventListener('pointermove',photoActivity,{signal:events.signal});
  owner.addEventListener('pointerdown',photoActivity,{signal:events.signal});
  owner.addEventListener('click',event=>{
   if(performance.now()<ignoreClickUntil&&!event.target.closest('.target-photo-controls')){
    event.preventDefault();event.stopPropagation();ignoreClickUntil=0;
   }
  },{capture:true,signal:events.signal});
  owner.addEventListener('keydown',event=>{
   if(available.length<2||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||
      !['ArrowLeft','ArrowRight'].includes(event.key)||!event.target.closest('.target-photo-controls,.target-photo-stage,.atlas-card'))return;
   event.preventDefault();
   step(event.key==='ArrowLeft'?-1:1);
  },{signal:events.signal});

  function paint(){
   const focused=controls.contains(document.activeElement)?document.activeElement:null;
   const media=available[index];
   const image=media&&picture(target.id,null,false,media,view==='tile');
   host.classList.toggle('atlas-personal-photo',view==='tile'&&media&&media.mode!=='reference');
   if(frame){
    frame.querySelector('.target-photo-controls')?.remove();
    frame.querySelector('.atlas-photo-credit')?.remove();
    frame.classList.toggle('atlas-photo-browse',available.length>1);
   }
   if(!image){
    host.replaceChildren(...placeholder);
    host.classList.remove('atlas-tile-photo','target-photo-swipe');
    host.onpointerdown=host.onpointerup=host.onpointercancel=null;
    if(view==='present'){
     const message=prefs.problem||(!['none','unavailable'].includes(selected(target.id).mode)?
      (legacy.reference_asset?'Selected reference unavailable; preference retained.':'No reference photograph available'):'');
     if(message){const text=node('p',message);text.className='target-no-photo';host.append(text);}
    }
    releaseGone();return;
   }
   const img=image.querySelector('img'),caption=image.querySelector('figcaption');
   if(view==='tile'){
    caption.remove();
    host.classList.add('atlas-tile-photo');
    host.replaceChildren(image);
    const credit=attribution(media);credit.classList.add('atlas-photo-credit');frame.append(credit);
    if(available.length>1){gestures(host);frame.append(controls);}
    else{
     host.classList.remove('target-photo-swipe');
     host.onpointerdown=host.onpointerup=host.onpointercancel=null;
    }
   }else{
    const stage=node('div');stage.className='target-photo-stage';
    if(view==='thumbnail'){
     const larger=node('button');larger.type='button';larger.className='target-photo-preview';
     larger.setAttribute('aria-label','View picture for '+target.name);
     larger.onclick=()=>openReference(target.id,target.name,null,media);
     caption.hidden=true;image.classList.add('target-photo-thumbnail');
     if(media.mode==='photo'&&!media.photo.receipt)img.classList.add('studio-personal-thumbnail');
     larger.append(image);stage.append(larger);
     const credit=node('small');credit.append(attribution(media));
     host.replaceChildren(stage,credit);
    }else{
     image.prepend(stage);stage.append(img);
     host.replaceChildren(image);
    }
    if(available.length>1){gestures(stage);stage.append(controls);}
   }
   position.textContent=(index+1)+' of '+available.length;
   if(focused?.isConnected)focused.focus({preventScroll:true});
   releaseGone();
  }
  paint();
 }
 document.addEventListener('openseestar:target-reviewed',event=>{ready.then(()=>{if(document.getElementById('identity-review')&&!document.getElementById('identity-review').hidden)controls(event.detail);});});
 ready.then(decorate);
 return installed={
  async referenceIds(){await ready;return [...primaryByTarget.keys()];},
  tile:(target,host,frame)=>browse(target,host,'tile',frame),
  thumbnail:(target,host)=>browse(target,host,'thumbnail'),
  reference:(target,host)=>browse(target,host,'reference'),
  present:(target,host)=>browse(target,host,'present'),
  decorate:()=>ready.then(decorate),
  choose(target){openChoices(target,Number.isFinite(target.ra_hours)?`RA ${target.ra_hours.toFixed(5)} h · Dec ${target.dec_degrees.toFixed(5)}° · ${target.frame}`:'Coordinates unavailable');}
 };
}

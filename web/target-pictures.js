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
   if(receipt.view==='thumbnail'){host.replaceChildren();installed.thumbnail(receipt.target,host);}
   else installed.present(receipt.target,host);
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
  refreshGalleryChoices().then(value=>{selections=value;changed(null);});
 });
 function galleryChanged(id){
  changed(id);
  try{storage.setItem('asterielle.gallery.changed',String(Date.now()));}catch{/* This window already has the update. */}
 }
 const api=async url=>{const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(10000)});if(!r.ok)throw new Error('Saved image unavailable');return r.json();};
 function referenceFor(target){const choice=prefs.get(target).reference_asset;return choice?byTarget.get(target)?.get(choice):primaryByTarget.get(target);}
 function link(text,url){const a=node('a',text);a.href=url;a.target='_blank';a.rel='noopener noreferrer';return a;}
 function picture(target,card=null,expanded=false,photo=null){
  const pref=photo?{mode:'photo',photo}:selected(target),ref=referenceFor(target);
  if(pref.mode==='photo'&&!pref.photo)return null;if(pref.mode==='none'||pref.mode==='unavailable'||pref.mode==='reference'&&!ref)return null;
  const figure=node('figure');figure.className='target-picture';const img=node('img'),caption=node('figcaption');img.classList.add('scientific-media');img.alt=pref.mode==='reference'?'Astronomical reference image':'Explicitly user-associated saved image';img.loading=expanded?'eager':'lazy';img.decoding='async';figure.append(img,caption);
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
    expand.onclick=()=>openReference(target,ref.title||img.alt);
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
    expand.onclick=()=>openReference(target,img.alt);
    caption.append(expand);
   }
  }else{
   const p=pref.photo?.receipt||pref.personal;caption.textContent=(p.synthetic?'SYNTHETIC SAVED IMAGE':'Your saved image')+' · association chosen by you; not a catalogue identity claim.';
   if(pref.photo?.fields?.title)caption.prepend(node('strong',pref.photo.fields.title+' · '));
   if(pref.photo)for(const value of Object.values(pref.photo.fields).filter(value=>value!==pref.photo.fields.title))caption.append(node('p',value));
   if(!expanded){
    const expand=node('button','View larger');expand.type='button';expand.className='reference-expand';
    expand.onclick=()=>openReference(target,pref.photo?.fields?.title||'Your saved image');caption.append(' ',expand);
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
 function openReference(target,name,photo=null){
  const image=picture(target,null,true,photo);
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
 document.addEventListener('openseestar:target-reviewed',event=>{ready.then(()=>{if(document.getElementById('identity-review')&&!document.getElementById('identity-review').hidden)controls(event.detail);});});
 ready.then(decorate);
 return installed={
  async referenceIds(){await ready;return [...primaryByTarget.keys()];},
  async tile(target,host,frame){
   await ready;
   if(!host.isConnected)return;
   const pref=selected(target.id),ref=referenceFor(target.id);
   host.classList.toggle('atlas-personal-photo',['photo','personal'].includes(pref.mode));
   const path=pref.mode==='photo'&&!pref.photo?.receipt&&pref.photo?photoUrl(pref.photo.id,'thumb',pref.photo.sha256):
      pref.mode==='reference'?ref?.path:null;
   if(!path){
    if(pref.mode==='personal'||pref.photo?.receipt){
     const image=picture(target.id);
     if(image){
      image.querySelector('figcaption').hidden=true;
      const img=image.querySelector('img');
      img.addEventListener('load',()=>host.classList.add('atlas-tile-photo'),{once:true});
      host.append(image);return;
     }
    }
    const label=host.querySelector('small');
    if(label&&['personal','photo'].includes(pref.mode))label.textContent='Personal picture selected';
    if(label&&pref.mode==='none')label.textContent='Picture hidden';
    return;
   }
   const image=node('img');image.className='scientific-media';image.loading='lazy';image.decoding='async';image.alt='';image.src=path;
   image.addEventListener('load',()=>{
    host.replaceChildren(image);host.classList.add('atlas-tile-photo');
    if(pref.mode==='reference'){
     const credit=link(ref.credit,ref.source_url);
     credit.className='atlas-photo-credit';
     frame.append(credit);
    }
   },{once:true});
   // Attach before lazy loading so the observer sees the tile's position.
   host.append(image);
  },
  async thumbnail(target,host){
   hosts.set(host,{target,view:'thumbnail'});host.dataset.privatePictureHost='';
   await ready;
   if(!host.isConnected)return;
   const pref=selected(target.id),ref=referenceFor(target.id);
   if(pref.mode==='none'||pref.mode==='unavailable'||pref.mode==='reference'&&!ref)return;
   const caption=pref.mode==='reference'?ref.credit:pref.photo?.fields?.photographer||'Personal photograph';
   const control=node('button');control.type='button';control.setAttribute('aria-label','View picture for '+target.name);
   control.onclick=()=>openReference(target.id,target.name);
   if(pref.mode==='photo'&&!pref.photo?.receipt&&pref.photo||pref.mode==='reference'){
    const image=node('img');image.alt='';image.loading='lazy';image.decoding='async';
    image.src=pref.mode==='reference'?ref.path:photoUrl(pref.photo.id,'thumb',pref.photo.sha256);
    if(pref.mode==='photo')image.classList.add('studio-personal-thumbnail');
    image.onerror=()=>control.remove();control.append(image);
   }
   else if(pref.mode==='personal'||pref.photo?.receipt){
    const figure=picture(target.id);
    if(figure){figure.querySelector('figcaption').hidden=true;control.append(figure);}
   }
   control.append(node('small',caption));host.append(control);
  },async reference(target,host){
   await ready;if(!host.isConnected)return;
   const photo=picture(target.id);if(photo)host.append(photo);
  },decorate:()=>ready.then(decorate),
  async present(target,host){hosts.set(host,{target,view:'present'});host.dataset.privatePictureHost='';await ready;if(!host.isConnected)return;host.replaceChildren();releaseGone();
   const image=picture(target.id);if(image)host.append(image);
   else if(selected(target.id).mode==='reference'&&!prefs.get(target.id).reference_asset){const placeholder=node('p','No reference photograph available');placeholder.className='target-no-photo';host.append(placeholder);}
   if(selected(target.id).mode==='reference'&&prefs.get(target.id).reference_asset&&!image)host.append(node('p','Selected reference unavailable; preference retained. No other image substituted.'));
   if(prefs.problem)host.append(node('p',prefs.problem));
  },
  choose(target){openChoices(target,Number.isFinite(target.ra_hours)?`RA ${target.ra_hours.toFixed(5)} h · Dec ${target.dec_degrees.toFixed(5)}° · ${target.frame}`:'Coordinates unavailable');}
 };
}

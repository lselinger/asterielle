// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
const base='/api/target-gallery/v1';
const MAX_RETAINED_SOURCE=40*1024**2;
const MAX_EDGE=2048;
const MAX_RETAINED_PIXELS=40_000_000;
const FIELDS=[
  ['title','Title',120],['description','Description',1000],['photographer','Photographer',140],
  ['equipment','Equipment',240],['integration','Integration',140],['attribution','Attribution',300],
];
function node(tag,text,cls) {
  const el=document.createElement(tag);
  if(text)el.textContent=text;
  if(cls)el.className=cls;
  return el;
}
function button(label,handler) {
  const el=node('button',label);
  el.type='button';
  el.onclick=handler;
  return el;
}
function label(text,input) {
  const el=node('label',text);
  el.append(input);
  return el;
}
function input(type,attrs={}) {
  const el=node('input');
  el.type=type;
  for(const [key,value] of Object.entries(attrs))el[key]=value;
  return el;
}
function read(path, options) {
  return fetch(path,{cache:'no-store',signal:AbortSignal.timeout(45000),...options}).then(async response=>{
    const payload=await response.json();
    if(!response.ok){
      const error=Error(payload.error||'Private picture storage is unavailable.');
      error.status=response.status;
      throw error;
    }
    return payload;
  });
}
const selections = {};
let choices;
let refreshGeneration = 0;
const session=new Map();

export function photoUrl(id,kind='image',revision){
  return base+'/'+id+'/'+kind+(revision?'?v='+encodeURIComponent(revision):'');
}
export function refreshGalleryChoices() {
  const generation = ++refreshGeneration;
  const refresh = read(base).then(response => {
    const next = response.selections;
    if (generation !== refreshGeneration || !next || typeof next !== 'object' || Array.isArray(next) ||
        !Object.values(next).every(row => Array.isArray(row?.photos))) return false;
    for (const key of Object.keys(selections)) delete selections[key];
    Object.assign(selections, next);
    return true;
  }).catch(() => false);
  choices = refresh.then(() => selections);
  return refresh;
}
export async function galleryChoicesReady(){
  if (!choices) refreshGalleryChoices();
  return choices;
}
export function chooseGalleryPicture(selections,target) {
  const selected=selections[target];
  if(!selected||selected.mode==='inherit')return null;
  if(selected.mode==='photo')return {mode:'photo',photo:selected.photos.find(p=>p.id===selected.preferred)};
  if(selected.mode!=='random')return {mode:selected.mode};
  const rows=selected.photos;
  if(!rows.length)return {mode:'none'};
  const key='asterielle.gallery.session.'+target;
  let id=session.get(key);
  if(!id)try{id=sessionStorage.getItem(key);}catch{/* Session memory still works. */}
  const prior=rows.find(photo=>photo.id===id);
  if(prior)return {mode:'photo',photo:prior};
  const next=rows[Math.floor(Math.random()*rows.length)];
  session.set(key,next.id);
  try{sessionStorage.setItem(key,next.id);}catch{/* Session memory still works. */}
  return {mode:'photo',photo:next};
}

async function save(target, revision, change, files) {
  const {csrf_token}=await read('/api/settings/v1');
  const headers={'X-OpenSeestar-CSRF':csrf_token};
  const value={target,revision,...change};
  let body;
  if(files){
    headers['Content-Type']='application/vnd.asterielle.target-photo';
    value.prepared_bytes=files.prepared.size;
    const text=new TextEncoder().encode(JSON.stringify(value));
    const prefix=new DataView(new ArrayBuffer(4));
    prefix.setUint32(0,text.length);
    body=new Blob([prefix.buffer,text,files.prepared,...(files.original?[files.original]:[])]);
  }else{
    headers['Content-Type']='application/json';
    body=JSON.stringify(value);
  }
  const result=await read(base,{method:'POST',headers,body});
  const all=await galleryChoicesReady();
  if(result.mode==='inherit'&&!result.photos.length)delete all[target];
  else all[target]={mode:result.mode,preferred:result.preferred,
    photos:result.mode==='none'?[]:result.photos};
  return result;
}
export async function addSavedPhoto(target,receipt) {
  const current=await getGallery(target);
  if(current.photos.some(p=>p.receipt?.id===receipt.id&&p.receipt?.product===receipt.product&&p.receipt?.sha256===receipt.sha256)){
    const found=current.photos.find(p=>p.receipt?.id===receipt.id&&p.receipt?.product===receipt.product&&p.receipt?.sha256===receipt.sha256);
    return save(target,current.revision,{action:'choose',mode:'photo',id:found.id});
  }
  return save(target,current.revision,{action:'associate',receipt,select:true});
}
export async function setGalleryMode(target,mode) {
  const current=await getGallery(target);
  if(!current.revision)return false;
  await save(target,current.revision,{action:'choose',mode});
  return true;
}
const getGallery=target=>read(base+'?'+new URLSearchParams({target}));

export function cropRect(width,height,turn,ratio,zoom,offsetX,offsetY) {
  const w=turn%180?height:width;
  const h=turn%180?width:height;
  const aspect=ratio||w/h;
  const cw=Math.min(w,h*aspect)/zoom;
  const ch=cw/aspect;
  return {w,h,cw,ch,x:(w-cw)*offsetX,y:(h-ch)*offsetY};
}
function exportCanvas(canvas,kind,quality) {
  return new Promise((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(Error('The photograph could not be prepared.')),kind,quality));
}

// Recognize supported formats and reject animation. The browser decodes
// and applies the source orientation before we measure its dimensions.
function checkSourceFormat(raw) {
  const bytes=new Uint8Array(raw), view=new DataView(raw);
  if(bytes.length>=24&&view.getUint32(0)===0x89504e47&&view.getUint32(4)===0x0d0a1a0a&&view.getUint32(12)===0x49484452){
    for(let pos=8;pos+12<=bytes.length;){
      const kind=view.getUint32(pos+4);
      if(kind===0x6163544c)throw Error('Choose a still PNG photograph.');
      if(kind===0x49444154)break;
      pos+=12+view.getUint32(pos);
    }
    return;
  }
  if(bytes.length<4||view.getUint16(0)!==0xffd8)throw Error('Choose a JPEG or still PNG photograph.');
}

function fieldsForm(initial={}) {
  const group=node('div','','studio-fields');
  const controls=new Map();
  for(const [key,title,limit] of FIELDS){
    const entry=key==='description'?node('textarea'):input('text');
    entry.name=key;entry.maxLength=limit;entry.value=initial[key]||'';
    group.append(label(title,entry));controls.set(key,entry);
  }
  return {group,values:()=>Object.fromEntries([...controls].map(([key,e])=>[key,e.value.trim()]).filter(([,v])=>v))};
}

function newDialog(title, cls) {
  const dialog=node('dialog','','target-picture-dialog '+cls);
  const header=node('div','','studio-header');
  const heading=node('h2',title);
  heading.id=cls+'-title';
  dialog.setAttribute('aria-labelledby',heading.id);
  header.append(heading,button('Close',()=>dialog.close()));
  const status=node('p','','studio-status');
  status.setAttribute('role','status');
  const content=node('div');
  dialog.append(header,status,content);
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  document.body.append(dialog);
  return {dialog,header,status,content};
}

function photoEditor({photo,submit}) {
  const {dialog,content,status}=newDialog(photo?'Replace photograph':'Import photograph','studio-editor');
  const stage=node('div','','studio-stage');
  const canvas=node('canvas');
  canvas.setAttribute('role','img');
  canvas.setAttribute('aria-label','Catalogue photograph crop preview');
  canvas.hidden=true;
  const empty=node('p','Choose a JPEG or PNG to preview your crop.','studio-empty');
  stage.append(empty,canvas);
  const tools=node('div','','studio-tools');
  const file=input('file',{accept:'image/jpeg,image/png','name':'photo-source'});
  const aspect=node('select');
  for(const [value,title] of [['0','Original aspect'],['1','Square · 1:1'],['1.3333333333333333','Standard · 4:3'],
    ['1.5','Photograph · 3:2'],[String(16/9),'Catalogue card · 16:9'],['0.75','Portrait · 3:4'],['free','Freeform']])
    aspect.append(new Option(title,value));
  const width=input('number',{value:'1',min:1,max:999,step:'any'});
  const height=input('number',{value:'1',min:1,max:999,step:'any'});
  const dimensions=node('div','','studio-aspect');
  dimensions.hidden=true;
  dimensions.append(label('Aspect width',width),label('Aspect height',height));
  const zoom=input('range',{min:1,max:8,step:.01,value:1});
  const x=input('range',{min:0,max:1,step:.002,value:.5});
  const y=input('range',{min:0,max:1,step:.002,value:.5});
  const quality=input('range',{min:60,max:97,step:1,value:92});
  const keep=input('checkbox',{disabled:true});
  const result=node('output');
  let source=null, bitmap=null, turn=0, generation=0, pointer=null, saving=false, stale=false;
  const metadata=fieldsForm(photo?.fields);
  const details=node('details');
  details.append(node('summary','Photograph details'),metadata.group);
  function range(name,control){
    return label(name,control);
  }
  const saveButton=button(photo?'Replace photograph':'Add photograph',async()=>{
    if(!bitmap||saving||stale)return;
    saving=true;
    saveButton.disabled=true;file.disabled=true;
    status.classList.remove('studio-error');
    status.textContent='Preparing the catalogue JPEG…';
    try{
      const output=document.createElement('canvas');
      draw(output,MAX_EDGE);
      const prepared=await exportCanvas(output,'image/png');
      await submit({prepared,original:keep.checked?source:null,quality:quality.valueAsNumber,fields:metadata.values()});
      dialog.close();
    }catch(error){
      stale=!!photo&&error.status===409;
      feedback('Import could not finish. '+error.message,true);
    }
    finally{saving=false;file.disabled=stale;saveButton.disabled=stale||!bitmap||canvas.hidden;}
  });
  saveButton.disabled=true;
  if(photo?.has_original)status.textContent='Replacing this entry also replaces its previously retained uploaded copy.';
  const close=dialog.querySelector('.studio-header button');
  close.onclick=()=>{if(!saving)dialog.close();};
  dialog.addEventListener('cancel',event=>{if(saving)event.preventDefault();});
  function ratio(){
    if(aspect.value!=='free')return Number(aspect.value);
    return width.valueAsNumber>0&&height.valueAsNumber>0?width.valueAsNumber/height.valueAsNumber:0;
  }
  function region(){
    return cropRect(bitmap.width,bitmap.height,turn,ratio(),zoom.valueAsNumber,x.valueAsNumber,y.valueAsNumber);
  }
  function draw(surface,max){
    const crop=region();
    const scale=Math.min(1,max/Math.max(crop.cw,crop.ch));
    surface.width=Math.max(1,Math.round(crop.cw*scale));
    surface.height=Math.max(1,Math.round(crop.ch*scale));
    const ctx=surface.getContext('2d',{alpha:false,colorSpace:'srgb'});
    if(!ctx)throw Error('The browser could not allocate a drawing surface.');
    ctx.fillStyle='#000';
    ctx.fillRect(0,0,surface.width,surface.height);
    ctx.imageSmoothingQuality='high';
    ctx.scale(surface.width/crop.cw,surface.height/crop.ch);
    ctx.translate(crop.w/2-crop.x,crop.h/2-crop.y);
    ctx.rotate(turn*Math.PI/180);
    ctx.drawImage(bitmap,-bitmap.width/2,-bitmap.height/2);
  }
  function feedback(message,error=false){
    status.textContent=message;
    status.classList.toggle('studio-error',error);
    empty.hidden=!canvas.hidden;
    empty.textContent=error?message:'Choose a JPEG or PNG to preview your crop.';
  }
  function fitPreview(){
    if(canvas.hidden)return;
    const css=getComputedStyle(stage);
    const width=stage.clientWidth-parseFloat(css.paddingLeft)-parseFloat(css.paddingRight);
    const height=stage.clientHeight-parseFloat(css.paddingTop)-parseFloat(css.paddingBottom);
    const scale=Math.min(width/canvas.width,height/canvas.height);
    if(scale>0){
      canvas.style.width=(canvas.width*scale)+'px';
      canvas.style.height=(canvas.height*scale)+'px';
    }
  }
  const observer=new ResizeObserver(fitPreview);
  observer.observe(stage);
  function repaint(){
    if(!bitmap)return false;
    try{draw(canvas,1440);}
    catch(error){
      canvas.hidden=true;saveButton.disabled=true;
      feedback('Preview could not be drawn. '+error.message,true);
      return false;
    }
    canvas.hidden=false;empty.hidden=true;fitPreview();
    saveButton.disabled=saving||stale;
    if(status.classList.contains('studio-error'))feedback('Preview ready.');

    const crop=region(), scale=Math.min(1,MAX_EDGE/Math.max(crop.cw,crop.ch));
    result.textContent=Math.max(1,Math.round(crop.cw*scale))+' × '+Math.max(1,Math.round(crop.ch*scale))+
      ' px · JPEG quality '+quality.value+' · '+turn+'°';
    return true;
  }
  function reset(){
    turn=0;aspect.value='0';dimensions.hidden=true;zoom.value=1;x.value=.5;y.value=.5;
    return repaint();
  }
  file.onchange=async()=>{
    const request=++generation;
    bitmap?.close();bitmap=null;source=null;saveButton.disabled=true;
    pointer=null;canvas.hidden=true;result.textContent='';keep.disabled=true;keep.title='';
    const next=file.files[0];
    if(!next){feedback('Choose a JPEG or PNG to begin.');return;}
    feedback('Reading source photograph…');
    try{
      if(!next.size)throw Error('Choose a nonempty JPEG or PNG photograph.');
      checkSourceFormat(await next.slice(0,2*1024**2).arrayBuffer());
      let decoded;
      try{decoded=await createImageBitmap(next,{imageOrientation:'from-image',colorSpaceConversion:'default'});}
      catch{throw Error('This JPEG or PNG could not be decoded. Try opening or exporting it again.');}
      if(request!==generation||!dialog.open){decoded.close();return;}
      bitmap=decoded;source=next;
      const {width:w,height:h}=decoded;
      const canRetain=next.size<=MAX_RETAINED_SOURCE&&w<=16000&&h<=16000&&w*h<=MAX_RETAINED_PIXELS;
      keep.disabled=!canRetain;
      if(!canRetain)keep.checked=false;
      if(reset())feedback(canRetain?
        'Drag to reposition or use the position sliders. Transparent areas appear black.' :
        'This source can be cropped and saved as a catalogue JPEG. Retaining the uploaded original requires at most 40 MiB, 40 megapixels and a 16,000-pixel edge.');
    }catch(error){if(request===generation)feedback(error.message,true);}
  };
  aspect.onchange=()=>{dimensions.hidden=aspect.value!=='free';repaint();};
  for(const control of [width,height,x,y,zoom,quality])control.oninput=repaint;
  canvas.onpointerdown=event=>{
    if(!bitmap||event.button!==0||pointer)return;
    pointer={id:event.pointerId,x:event.clientX,y:event.clientY};
    canvas.setPointerCapture(event.pointerId);
  };
  canvas.onpointermove=event=>{
    if(pointer?.id!==event.pointerId)return;
    const box=canvas.getBoundingClientRect(),crop=region();
    if(crop.w>crop.cw)x.value=Math.min(1,Math.max(0,x.valueAsNumber-(event.clientX-pointer.x)/box.width*crop.cw/(crop.w-crop.cw)));
    if(crop.h>crop.ch)y.value=Math.min(1,Math.max(0,y.valueAsNumber-(event.clientY-pointer.y)/box.height*crop.ch/(crop.h-crop.ch)));
    pointer.x=event.clientX;pointer.y=event.clientY;repaint();
  };
  for(const event of ['pointerup','pointercancel','lostpointercapture'])canvas.addEventListener(event,()=>{pointer=null;});
  const transforms=node('div','','button-row');
  transforms.append(button('Rotate left',()=>{turn=(turn+270)%360;repaint();}),
    button('Rotate right',()=>{turn=(turn+90)%360;repaint();}),button('Reset framing',reset));
  tools.append(label('JPEG or PNG source',file),label('Crop aspect',aspect),dimensions,transforms,
    range('Zoom',zoom),range('Horizontal position',x),range('Vertical position',y),
    range('JPEG quality',quality),label('Retain uploaded original privately',keep),details);
  const layout=node('div','','studio-layout');layout.append(stage,tools);
  const actions=node('div','','studio-footer');actions.append(result,saveButton);
  content.className='studio-editor-content';
  content.append(layout,actions);
  dialog.addEventListener('close',()=>{generation++;observer.disconnect();bitmap?.close();},{once:true});
  dialog.showModal();
}

export function openPictureStudio(target,{changed,view,legacy,legacySelected,onRestore}) {
  const {dialog,content,status}=newDialog('Pictures · '+target.name,'studio-gallery');
  let state;
  const refresh=async()=>{
    try{
      state=await getGallery(target.id);
      if(dialog.open)paint();
    }catch(error){status.textContent=error.message;}
  };
  let busy=false;
  const update=async(change,files,revision=state.revision)=>{
    if(busy)throw Error('Wait for the current gallery change.');
    busy=true;
    try{
      state=await save(target.id,revision,change,files);
      if(dialog.open){
        paint();
        status.textContent='Gallery saved privately.';
        content.querySelector('button')?.focus({preventScroll:true});
      }
      if(change.action==='choose'&&change.mode==='reference')onRestore?.();
      changed();
    }catch(error){
      await refresh();
      throw error;
    }finally{busy=false;}
  };
  const act=(change,files)=>update(change,files).catch(error=>{status.textContent=error.message;});
  // Bind the displayed photograph and gallery revision together. Refreshing
  // the parent list must never reauthorize an already open photo editor.
  function bindPhotoEdit(photo,revision){
    const id=photo.id;
    let invalidated=false;
    return async(change,files)=>{
      if(invalidated)throw Error('Close this dialog and review the latest photograph before editing.');
      try{return await update({...change,id},files,revision);}
      catch(error){
        if(error.status===409){
          invalidated=true;
          error.message+=' Close this dialog and review the latest photograph before editing.';
        }
        throw error;
      }
    };
  }
  function edit(photo,revision){
    const replace=photo&&bindPhotoEdit(photo,revision);
    photoEditor({photo,submit:({prepared,original,quality,fields})=>replace
      ?replace({action:'replace',quality,fields},{prepared,original})
      :update({action:'import',quality,fields,select:true},{prepared,original})});
  }
  function details(photo,revision){
    const submit=bindPhotoEdit(photo,revision);
    const sub=newDialog('Photograph details','studio-details');
    const form=fieldsForm(photo.fields);
    const confirm=button('Save details',async()=>{
      confirm.disabled=true;
      try{await submit({action:'details',fields:form.values()});sub.dialog.close();}
      catch(error){confirm.disabled=error.status===409;sub.status.textContent=error.message;}
    });
    sub.content.append(form.group,confirm);
    sub.dialog.showModal();
  }
  function remove(photo,revision){
    const submit=bindPhotoEdit(photo,revision);
    const sub=newDialog('Remove photograph?','studio-remove');
    const confirm=button('Remove photograph',async()=>{
      confirm.disabled=true;
      try{await submit({action:'delete'});sub.dialog.close();}
      catch(error){confirm.disabled=error.status===409;sub.status.textContent=error.message;}
    });
    const title=photo.fields.title||'Selected photograph';
    sub.content.append(node('p',title),node('p',photo.receipt?
      'This removes its association with this target. The saved capture or stack remains in your library.':
      'This removes the catalogue image and any retained uploaded copy from this private gallery.'),confirm);
    sub.dialog.showModal();
  }
  function paint(){
    content.replaceChildren();
    const controls=node('div','','studio-gallery-actions');
    const add=button('Import photograph',()=>edit(null));
    add.disabled=state.photos.length>=state.photo_limit;
    controls.append(add,
      button('Random this session',()=>act({action:'choose',mode:'random'})),
      button('Restore reference',()=>act({action:'choose',mode:'reference'})),
      button('No image',()=>act({action:'choose',mode:'none'})));
    controls.children[1].disabled=!state.photos.length;
    for(const [mode,position] of [['random',1],['reference',2],['none',3]])controls.children[position].setAttribute('aria-pressed',String(state.mode===mode));
    if(legacy&&!state.photos.some(photo=>photo.receipt?.sha256===legacy.sha256)){
      const keep=button('Add previously selected saved image',()=>act({action:'associate',receipt:legacy,select:state.mode==='inherit'}));
      keep.disabled=add.disabled;controls.append(keep);
    }
    const revision=state.revision;
    const list=node('ul','','studio-gallery-list');
    for(const photo of state.photos){
      const row=node('li');
      const name=photo.fields.title||(photo.receipt?(photo.receipt.synthetic?'Simulated saved image':'Saved '+photo.receipt.kind):'Imported photograph');
      const preview=button(name,()=>view(photo,name));
      preview.className='studio-gallery-item';
      if(!photo.receipt){
        const thumb=node('img');thumb.src=photoUrl(photo.id,'thumb',photo.sha256);thumb.alt='';thumb.loading='lazy';
        preview.prepend(thumb);
      }
      const tools=node('div','','button-row');
      const preferred=state.mode==='photo'&&state.preferred===photo.id;
      const prefer=button(preferred?'Preferred':'Make preferred',()=>act({action:'choose',mode:'photo',id:photo.id}));
      prefer.setAttribute('aria-pressed',String(preferred));
      tools.append(prefer,button('Edit details',()=>details(photo,revision)),button('Replace',()=>edit(photo,revision)),button('Remove',()=>remove(photo,revision)));
      if(photo.has_original){
        const original=node('a','Download retained original');original.href=photoUrl(photo.id,'original');tools.append(original);
      }
      row.append(preview,tools);list.append(row);
    }
    const settings=node('details');
    const limit=input('number',{min:Math.max(1,state.photos.length),max:50,value:state.photo_limit});
    settings.append(node('summary','Gallery settings'),label('Photographs per target',limit),
      button('Save limit',()=>act({action:'limit',limit:limit.valueAsNumber})));
    const count=node('p',state.photos.length+' of '+state.photo_limit+' photographs · private to this observatory');
    content.append(controls,count,list,settings);
  }
  status.textContent='Loading private gallery…';
  dialog.showModal();
  refresh().then(async()=>{
    if(!state||!dialog.open)return;
    if(status.textContent==='Loading private gallery…')status.textContent='';
    if(!legacy||state.photos.length||state.revision)return;
    try{
      await update({action:'associate',receipt:legacy,select:legacySelected});
      status.textContent='Your previous saved image is in the gallery.';
    }catch(error){status.textContent=error.message+' Your previous browser preference was kept.';}
  });
}

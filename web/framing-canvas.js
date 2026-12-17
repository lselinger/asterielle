// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {basis, dot, radians} from '/framing-geometry.js';
import {initialFramingPhoto} from '/framing-state.js';

const SURVEYS={
  dss:{name:'DSS2 Colour · Optical',maxOrder:9,credit:'STScI/NASA, Palomar & UK Schmidt · CDS colour · CC BY-NC-SA 4.0'},
  wise:{name:'AllWISE · Infrared',maxOrder:8,credit:'IPAC/NASA & CDS · W4 / W2 / W1 false colour'},
};
const personal='/api/framing/v1/personal';
const route='/api/framing/v1/sky', preference='asterielle.sky-canvas.v1';
const el=id=>document.getElementById(id);
function readPreferences(){
  try{return JSON.parse(localStorage.getItem(preference))||{};}catch{return {};}
}

export function createSkyCanvas(api,fitPhotograph,photoChanged){
  const picture=el('sky-photo'), ctx=picture.getContext('2d',{alpha:true});
  const select=el('sky-source'), online=el('sky-online'), status=el('sky-status');
  const prefs=readPreferences(), approvals=new Set(Array.isArray(prefs.approvals)?prefs.approvals:[]);
  let worker, last, current, chosen='', consent='', timer, pending, sequence=0;
  let counts;
  const personalPhoto=el('personal-sky-photo');
  let personalImages=new Map(), personalScene, personalRequest, personalURL, settingsReturn;
  let stretch='balanced', importing=false, archiveGeneration=0, sourceVersion=0;
  const isPersonal=source=>source.startsWith('personal:');
  function clearPersonal(){
    personalRequest?.abort();
    personalScene=null;
    photoChanged(null);
    el('find-personal-sky').hidden=true;
    personalPhoto.hidden=true;
    personalPhoto.removeAttribute('src');
    if(personalURL)URL.revokeObjectURL(personalURL);
    personalURL=null;
  }
  const clear=()=>{last=null;picture.hidden=true;};
  const surface=picture.parentElement;

  function projectRaster(image,a,b){
    if(!a||!b){image.hidden=true;return;}
    const [centre,right,up]=a.view;
    // Both rasters live in TAN planes. Their projective mapping is exact
    // without any fit to image features or registration against the camera.
    const X=right.map(x=>x/a.factor),Y=up.map(y=>-y/a.factor);
    const left=a.left??-a.width/2/a.factor,top=a.top??a.height/2/a.factor;
    const origin=centre.map((c,i)=>c+left*right[i]+top*up[i]);
    const rays=[X,Y,origin],z=rays.map(v=>dot(v,b.view[0]));
    if([0,a.width].some(x=>[0,a.height].some(y=>z[0]*x+z[1]*y+z[2]<=.1))){
      image.hidden=true;
      return;
    }
    const u=rays.map((v,i)=>b.width/2*z[i]+b.factor*dot(v,b.view[1]));
    const v=rays.map((ray,i)=>b.height/2*z[i]-b.factor*dot(ray,b.view[2]));
    image.style.transform='matrix3d('+[u[0],v[0],0,z[0],u[1],v[1],0,z[1],0,0,1,0,u[2],v[2],0,z[2]].join(',')+')';
    image.hidden=false;
  }
  function projectRetained(){
    if(!last||last.source!==chosen){clear();return;}
    if(last.scene!==current)projectRaster(picture,last.scene,current);
  }
  function updateStatus(message){
    status.textContent=message;
  }
  function startWorker(){
    if(worker)return;
    worker=new Worker('/framing-sky-worker.js',{type:'module'});
    worker.onerror=()=>{
      worker.terminate();worker=null;
      clear();
      if(!chosen||isPersonal(chosen))return;
      status.dataset.pending='false';
      updateStatus('Photographic rendering unavailable · catalogue chart active');
      surface.classList.remove('has-photography');
    };
    worker.onmessage=({data})=>{
      if(!pending||data.id!==pending.id||chosen!==pending.source)return;
      if(data.kind==='tile'){
        counts[data.origin]=(counts[data.origin]||0)+1;
        counts.bytes+=data.bytes;
        return;
      }
      if(data.drawn){
        picture.width=data.width;picture.height=data.height;
        ctx.putImageData(new ImageData(new Uint8ClampedArray(data.image),data.width,data.height),0,0);
        last={scene:pending.scene,source:chosen};
        picture.style.width=last.scene.width+'px';picture.style.height=last.scene.height+'px';
        picture.style.transform='none';
        picture.hidden=false;
        projectRetained();
      }else if(current===pending.scene&&!data.pending){clear();}
      surface.classList.toggle('has-photography',!!last);
      if(current!==pending.scene)return;
      const coverage=Math.round(100*data.drawn/(data.width*data.height));
      const message=data.pending?'Loading sky imagery…':data.drawn===0?
        (online.checked?'Survey imagery unavailable · catalogue chart active':'No saved imagery here · catalogue chart active'):
        coverage<100?coverage+'% photographed · catalogue fills gaps':
        data.coarse?'Survey overview · fine imagery unavailable':'Survey imagery ready';
      updateStatus(message);
      status.dataset.coverage=String(coverage);
      status.dataset.pending=String(data.pending);
      status.dataset.overview=String(!!data.coarse);
      status.dataset.tiles=JSON.stringify(counts);
      status.dataset.paintMs=String(Math.round(performance.now()-pending.start));
    };
  }

  function send(){
    if(!chosen||!current||isPersonal(chosen))return;
    try{startWorker();}catch{
      status.dataset.pending='false';
      updateStatus('Photographic rendering unavailable · catalogue chart active');
      return;
    }
    const scene=current;
    const size=Math.min(1,900/Math.max(scene.width,scene.height));
    const width=Math.max(1,Math.round(scene.width*size)),height=Math.max(1,Math.round(scene.height*size));
    const step=scene.width/(scene.factor*width);
    const order=Math.max(0,Math.min(SURVEYS[chosen].maxOrder,
      Math.floor(Math.log2((412.26*radians/3600)/step))));
    const mode=online.checked?'online':'cache';
    counts={bytes:0};
    pending={id:++sequence,scene,source:chosen,start:performance.now()};
    status.dataset.pending='true';
    updateStatus(last?'Refreshing sky imagery…':'Loading sky imagery…');
    worker.postMessage({id:pending.id,source:chosen,mode,order,width,height,step,
      view:scene.view, yStep:scene.height/(scene.factor*height)});
  }
  function changeView(scene){
    current=scene;
    if(isPersonal(chosen)){
      placePersonal();
      return;
    }
    if(!chosen)return;
    projectRetained();
    status.dataset.pending='true';
    // Do not queue a detailed projection for each pointer event. The last
    // registered patch supplies instant motion until a new view settles.
    clearTimeout(timer);
    timer=setTimeout(send,150);
  }
  function applySource(source,persist=true){
    sourceVersion++;
    clearTimeout(timer);
    if(source!==chosen){clear();clearPersonal();surface.classList.remove('has-photography');}
    chosen=source;
    pending=null;
    worker?.postMessage({});
    select.value=source;
    const survey=SURVEYS[source], photograph=personalImages.get(source.slice(9));
    online.disabled=!survey;
    el('sky-credit').textContent=survey?survey.credit:photograph?
      photograph.kind+' · '+photograph.name:'Local astronomical catalogue';
    el('sky-info').hidden=!survey;
    try{
      if(persist)localStorage.setItem(preference,JSON.stringify({source,stretch,online:online.checked,approvals:[...approvals]}));
    }catch{/* Browsing still works with storage disabled. */}
    if(photograph)showPersonal(photograph.id);
    else if(survey)send();
    else{
      status.dataset.pending='false';
      updateStatus('Offline catalogue chart');
    }
  }

  function choose(source){
    if(source==='manage-personal'){
      select.value=chosen;
      openPersonal();
      return;
    }
    if(SURVEYS[source]&&!approvals.has(source)){
      consent=source;
      el('survey-title').textContent=SURVEYS[source].name;
      el('survey-use').textContent=source==='dss'?
        'DSS imagery is offered for eligible noncommercial use under CC BY-NC-SA 4.0.':
        'AllWISE is false-colour infrared imagery. Its colours represent infrared bands.';
      select.value=chosen;
      el('survey-consent').showModal();
      return;
    }
    applySource(source);
  }
  select.onchange=()=>choose(select.value);
  el('survey-allow').onclick=()=>{
    if(!consent)return;
    approvals.add(consent);online.checked=true;
    applySource(consent);
    el('survey-consent').close();
  };
  el('survey-consent').onclose=()=>{
    consent='';select.focus();
  };
  online.onchange=()=>applySource(chosen);
  el('sky-retry').onclick=()=>{if(isPersonal(chosen))showPersonal(chosen.slice(9));else{worker?.postMessage({clear:true});send();}};

  async function showCache(){
    const data=await api(route);
    el('cache-limit').value=data.mib;
    el('cache-status').textContent=(data.used/1048576).toFixed(1)+' MiB of survey tiles';
  }
  el('sky-settings').onclick=async()=>{
    el('cache-dialog').showModal();
    try{await showCache();}catch{el('cache-status').textContent='Imagery cache unavailable.';}
  };
  el('cache-dialog').onclose=()=>el('sky-settings').focus();
  async function saveCache(action){
    const form=el('cache-form');
    const buttons=[...form.querySelectorAll('button[type=submit],#cache-clear')];
    buttons.forEach(button=>button.disabled=true);
    try{
      const settings=await api('/api/settings/v1');
      await api(route,{method:'POST',headers:{'Content-Type':'application/json',
        'X-OpenSeestar-CSRF':settings.csrf_token},body:JSON.stringify(action)});
      if(action.action==='clear')online.checked=false;
      worker?.postMessage({clear:true});
      clear();applySource(chosen);
      await showCache();
    }catch(error){el('cache-status').textContent=error.message;}
    finally{buttons.forEach(button=>button.disabled=false);}
  }
  el('cache-form').onsubmit=event=>{
    event.preventDefault();
    saveCache({action:'limit',mib:el('cache-limit').valueAsNumber});
  };
  el('cache-clear').onclick=()=>saveCache({action:'clear'});
  function placePersonal(){
    projectRaster(personalPhoto,personalScene,current);
    surface.classList.toggle('has-photography',!personalPhoto.hidden);
  }
  async function showPersonal(id){
    clearPersonal();
    surface.classList.remove('has-photography');
    const request=new AbortController();
    personalRequest=request;
    const signal=AbortSignal.any([request.signal,AbortSignal.timeout(60000)]);
    const query='?'+new URLSearchParams({stretch});
    const began=performance.now();
    status.dataset.pending='true';
    delete status.dataset.coverage;
    updateStatus('Preparing registered FITS…');
    try{
      const data=await api(personal+'/'+id+query,{signal});
      const response=await fetch(personal+'/'+id+'/preview'+query,{signal,cache:'no-store'});
      if(!response.ok)throw Error('The FITS preview is unavailable.');
      const bytes=await response.blob();
      if(signal.aborted)return;
      personalURL=URL.createObjectURL(bytes);
      personalPhoto.src=personalURL;
      await personalPhoto.decode();
      if(signal.aborted)return;
      personalScene={view:basis(data.ra_hours,data.dec_degrees),width:data.width,height:data.height,
        factor:1/data.step,left:data.left,top:data.top};
      personalPhoto.style.width=data.width+'px';
      personalPhoto.style.height=data.height+'px';
      const pose=data.alignment&&{...data.alignment,ra_hours:data.ra_hours,dec_degrees:data.dec_degrees,
        name:data.name,kind:data.kind};
      photoChanged(pose);
      placePersonal();
      el('find-personal-sky').hidden=false;
      status.dataset.pending='false';
      status.dataset.paintMs=String(Math.round(performance.now()-began));
      updateStatus((data.display||'Personal FITS')+' · catalogue outside photo coverage');
    }catch(error){
      if(request.signal.aborted)return;
      clearPersonal();
      surface.classList.remove('has-photography');
      status.dataset.pending='false';
      updateStatus(error.message+' Catalogue chart active.');
    }
  }

  el('find-personal-sky').onclick=()=>{if(personalScene)fitPhotograph(personalScene);};

  const picker=el('personal-sky-picker'), dialog=el('personal-sky-dialog'), info=el('personal-sky-status');
  const dataset=el('personal-sky-dataset'), archiveFile=el('personal-sky-archive-file');
  const upload=el('personal-sky-file');
  function updatePicker(){
    const selected=personalImages.get(picker.value);
    const original=el('personal-sky-original');
    el('personal-sky-use').disabled=!selected||importing;
    original.hidden=!selected||selected.linked;
    if(selected&&!selected.linked)original.href=personal+'/'+selected.id+'/original';
  }
  picker.onchange=updatePicker;

  async function library(){
    const data=await api(personal);
    const active=picker.value||chosen.slice(9);
    personalImages=new Map(data.images.map(image=>[image.id,image]));
    el('sky-personal-options').replaceChildren(...data.images.map(image=>new Option(image.name,'personal:'+image.id)));
    picker.replaceChildren(new Option(data.images.length?'Choose a registered FITS':'No registered FITS',''),
      ...data.images.map(image=>new Option(image.name,image.id)));
    if(personalImages.has(active))picker.value=active;
    select.value=chosen;
    const previousArchive=dataset.value;
    dataset.replaceChildren(new Option('Choose an archive',''),
      ...data.archives.map(archive=>new Option(archive.name,archive.id)));
    if(data.archives.some(archive=>archive.id===previousArchive))dataset.value=previousArchive;
    else if(previousArchive)dataset.onchange();
    el('personal-sky-archive').hidden=!data.archives.length;
    updatePicker();
  }
  async function openPersonal(){
    settingsReturn=document.activeElement;
    info.textContent='';
    el('personal-sky-stretch').value=stretch;
    dialog.showModal();
    try{await library();}
    catch(error){info.textContent=error.message;}
  }
  el('sky-personal').onclick=openPersonal;
  dialog.onclose=()=>settingsReturn?.focus();
  dataset.onchange=async()=>{
    const generation=++archiveGeneration;
    archiveFile.replaceChildren(new Option('Choose an archived FITS',''));
    archiveFile.disabled=true;
    if(!dataset.value)return;
    upload.value='';
    try{
      const result=await api(personal+'/archive?'+new URLSearchParams({dataset:dataset.value}));
      if(generation!==archiveGeneration)return;
      archiveFile.append(...result.files.map(file=>new Option(file==='native-stack'?'Registered FITS stack':file,file)));
      archiveFile.disabled=!result.files.length;
      info.textContent=result.limited?'Showing the first 200 archive images.':'';
    }catch(error){if(generation===archiveGeneration)info.textContent=error.message;}
  };
  upload.onchange=()=>{if(upload.files.length){dataset.value='';dataset.onchange();}};
  el('personal-sky-form').onsubmit=async event=>{
    event.preventDefault();
    if(importing)return;
    const file=upload.files[0], solve=el('personal-sky-solve').checked;
    if(!file&&(!dataset.value||!archiveFile.value)){
      info.textContent='Choose a FITS file to upload or link.';
      return;
    }
    if(file&&file.size>128*1024**2){info.textContent='Choose a FITS of at most 128 MiB.';return;}
    importing=true;
    el('personal-sky-add').disabled=true;
    updatePicker();
    info.textContent=solve?'Reading FITS and checking registration. A local solve can take a moment.':'Checking FITS registration…';
    try{
      const settings=await api('/api/settings/v1');
      const headers={'X-OpenSeestar-CSRF':settings.csrf_token};
      if(file){
        headers['Content-Type']='application/fits';
        headers['X-Sky-Filename']=encodeURIComponent(file.name);
        headers['X-Sky-Solve']=solve?'1':'0';
      }else headers['Content-Type']='application/json';
      const added=await api(personal,{method:'POST',headers,signal:AbortSignal.timeout(120000),
        body:file||JSON.stringify({dataset:dataset.value,file:archiveFile.value,solve})});
      await library();
      picker.value=added.id;
      const detail=added.stars?' · '+added.stars+' matched stars · '+added.held_px.toFixed(2)+' px held-out median':'';
      info.textContent=added.kind+detail+' · '+(added.linked?'Archive linked':'Original preserved')+'.';
      upload.value='';
    }catch(error){info.textContent=error.message;}
    finally{
      importing=false;
      el('personal-sky-add').disabled=false;
      updatePicker();
    }
  };
  el('personal-sky-use').onclick=()=>{
    if(!personalImages.has(picker.value))return;
    stretch=el('personal-sky-stretch').value;
    applySource('personal:'+picker.value);
    dialog.close();
  };

  async function init({handoff, project=false, reference=null}={}){
    const initial=handoff??prefs;
    online.checked=initial.online!==false;
    stretch=['balanced','faint','linear'].includes(initial.stretch)?initial.stretch:'balanced';
    if(Object.hasOwn(SURVEYS,initial.source)&&approvals.has(initial.source))applySource(initial.source,false);

    // Project entry uses its own reference. A validated pop-out handoff represents
    // a deliberate viewing choice for the same draft.
    const photo=initialFramingPhoto(initial.source,{project,detachedDraft:!!handoff,reference});
    const version=sourceVersion;
    try{
      await library();
      if(version!==sourceVersion||!photo)return;
      if(personalImages.has(photo))applySource('personal:'+photo,false);
      else if(project&&!handoff)updateStatus('Project reference is unavailable or unregistered. Choose another background.');
    }catch{
      if(photo&&version===sourceVersion)updateStatus('The personal FITS library is unavailable. Choose another background.');
    }
  }
  async function openArchive(id) {
    await openPersonal();
    if(!Array.from(dataset.options).some(option=>option.value===id)){
      info.textContent='This archive is unavailable for registering a framing reference.';
      return;
    }
    dataset.value=id;
    await dataset.onchange();
    if(Array.from(archiveFile.options).some(option=>option.value==='native-stack'))archiveFile.value='native-stack';
  }
  return {init,changeView,openArchive,preferences:()=>({source:chosen,stretch,online:online.checked})};
}

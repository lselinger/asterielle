// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {imageProvenance} from '/picture-sources.js';
import {pinPopover} from '/observatory-preferences.js';
import {finishSession,photographicFinish} from '/photographic-finish.js';
const preference = 'asterielle.picture-frame.v1';

export function recordedFrame(state, mode) {
  if ((state?.source !== 'recorded' && !state?.independent_stack) || !state.stack_revision) return null;
  if (state.recorded_outcome) {
    const kind = mode === 'actual' && state.recorded_products?.includes('actual') ? 'actual' : 'preview';
    return state.recorded_products?.includes('preview') ? '/api/observe/v1/recorded/'+state.id+'/'+kind : null;
  }
  return '/api/observe/v1/preview?'+new URLSearchParams({
    session:state.id, revision:state.stack_revision, mode,
  });
}

export function observingFrame(state, mode) {
  if (state?.source==='simulator' && state.virtual_optics && !state.stack_revision)
    return '/api/preview/v1/frame/'+state.virtual_optics.id;
  if (state?.independent_stack)
    return recordedFrame(state,mode);
  if (state?.source === 'recorded') return recordedFrame(state, mode);
  if (!state?.source || ['disconnected','disconnecting','stopped','failed','action_required'].includes(state.phase)) return null;
  if (state.source === 'telescope') {
    return state.phase === 'imaging' && state.native_session && state.stats?.accepted
      ? '/api/observe/v1/preview?'+new URLSearchParams({session:state.id,revision:state.stats.accepted}) : null;
  }
  if (state.stack_revision) return '/api/observe/v1/preview?'+new URLSearchParams({session:state.id,revision:state.stack_revision});
  return state.preview_id ? '/api/captures/v1/'+state.preview_id+'/preview' : null;
}

export function libraryFrame(state,mode) {
  return state?.display || observingFrame(state,mode);
}

export function imageIdentity(state) {
  if (!state?.id) return '';
  const source = state.source==='indoor'?'Indoor Hybrid · emulated sky':imageProvenance(state).label;
  const outcome = state.recorded_outcome;
  const phase = outcome === 'completed' ? 'Completed' :
    outcome === 'failed' || state.phase === 'failed' ? 'Interrupted' :
    outcome === 'stopped' ? 'Stopped' :
    state.archive && !state.phase ? 'Historical' :
    state.phase === 'stopped' ? 'Completed' :
    state.phase === 'stopping' ? 'Stopping' :
    state.phase === 'imaging' ? 'Active' : '';
  const target = state.observing_target?.name || state.name || state.filename;
  return [target, source, phase].filter(Boolean).join(' · ');
}

// Carry the origin in an ordinary image comment without changing its pixels.
async function annotatePresentation(blob, label){
  const comment=new TextEncoder().encode('Asterielle: '+label);
  if(blob.type==='image/jpeg'){
    const length=comment.length+2;
    return new Blob([blob.slice(0,2),Uint8Array.of(255,254,length>>8,length&255),
      comment,blob.slice(2)],{type:blob.type});
  }
  const text=new TextEncoder().encode('Description\0Asterielle: '+label);
  const bytes=new Uint8Array(text.length+12), view=new DataView(bytes.buffer);
  view.setUint32(0,text.length);
  bytes.set([116,69,88,116],4); // PNG tEXt
  bytes.set(text,8);
  let crc=0xffffffff;
  for(const value of bytes.subarray(4,-4)){
    crc^=value;
    for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);
  }
  view.setUint32(bytes.length-4,crc^0xffffffff);
  return new Blob([blob.slice(0,33),bytes,blob.slice(33)],{type:blob.type});
}

export function temporaryImageBrightness(host, button) {
  let timeout;
  let owner;
  const theme = () => host.ownerDocument.documentElement.dataset.theme;
  function reset() {
    clearTimeout(timeout);
    delete host.dataset.brightImage;
    button.setAttribute('aria-pressed','false');
    button.textContent='Brighten image for 1 minute';
    button.hidden=theme()!=='red-night-vision';
  }
  button.classList.add('night-brightness-toggle');
  button.addEventListener('click',()=>{
    if (theme()!=='red-night-vision' || host.dataset.brightImage) {reset();return;}
    host.dataset.brightImage='true';
    button.setAttribute('aria-pressed','true');
    button.textContent='Dim image';
    timeout=setTimeout(reset,60000);
  });
  function visibility() {
    if (owner.hidden) reset();
  }
  function bindDocument() {
    owner?.removeEventListener('visibilitychange',visibility);
    owner?.defaultView?.removeEventListener('pagehide',reset);
    owner=host.ownerDocument;
    owner.addEventListener('visibilitychange',visibility);
    owner.defaultView?.addEventListener('pagehide',reset);
    reset();
  }
  bindDocument();
  return {reset,bindDocument};
}

export function pictureFrame(host, {popout=false, geometry=()=>{}, preview=recordedFrame, archive=null, menuExtras=null, initialView=null, saveView=null, binding=null, showIdentity=true, finishTrigger=null}={}) {
  let settings={mode:'artistic', strength:0, angle:0, zoom:1, x:0, y:0};
  try {
    const saved=JSON.parse(localStorage.getItem(preference));
    if (saved && ['actual','artistic'].includes(saved.mode)) Object.assign(settings,saved);
  } catch {}
  if(saveView){settings.mode='artistic';settings.strength=0;}
  if(initialView){
    for(const key of ['angle','zoom','x','y','strength'])if(Number.isFinite(initialView[key]))settings[key]=initialView[key];
    if(['actual','artistic'].includes(initialView.mode))settings.mode=initialView.mode;
  }
  const make=(tag,text)=>{
    const element=document.createElement(tag);
    if(text) element.textContent=text;
    return element;
  };
  const stage=make('div'), canvas=make('canvas'), placeholder=make('span','Waiting for the integrated image');
  const menu=make('div'), trigger=make('button','⋯');
  host.classList.add('picture-frame');
  stage.className='picture-stage';
  stage.tabIndex=0;
  stage.setAttribute('aria-label','Image viewport');
  placeholder.className='picture-placeholder';
  menu.className='picture-menu';
  menu.hidden=true;
  trigger.className='picture-trigger';
  trigger.type='button';
  trigger.setAttribute('aria-label','Picture Frame controls');
  trigger.setAttribute('aria-expanded','false');
  canvas.hidden=true;
  canvas.setAttribute('aria-label','Observing image');
  canvas.setAttribute('role','img');
  stage.append(canvas,placeholder);
  const caption=make('div');
  caption.className='picture-identity';
  caption.hidden=true;
  host.append(stage,caption,trigger,menu);
  let state, current=null, published=null, desired=null, loading=null, lastFailure=0, session=null;
  let width=0, height=0, floating=null, reportedAspect=false;
  let detached=null, finish=null;
  const scratch=document.createElement('canvas');
  const context=canvas.getContext('2d');
  const pixels=scratch.getContext('2d',{willReadFrequently:true});

  function layout() {
    const rotated=settings.angle%180!==0;
    const image=finish?.image()||current;
    const w=image ? (rotated?image.height:image.width) : 9;
    const h=image ? (rotated?image.width:image.height) : 16;
    if (Math.abs(w/h-width/height)>.005 || !width || (image&&!reportedAspect)) {
      stage.style.aspectRatio=w+'/'+h;
      host.style.setProperty('--picture-ratio',w/h);
      width=w;
      height=h;
      if(image){reportedAspect=true;geometry(image.width,image.height,settings.angle);}
    }
  }
  function draw() {
    const finished=finish?.image();
    host.classList.toggle('has-photographic-finish',Boolean(finished));
    const image=finished||current;
    if(!image) return;
    // Process the next picture off screen, then copy it into the persistent viewport.
    const rotated=settings.angle%180!==0;
    const w=rotated?image.height:image.width, h=rotated?image.width:image.height;
    if(scratch.width!==w) scratch.width=w;
    if(scratch.height!==h) scratch.height=h;
    pixels.setTransform(1,0,0,1,0,0);
    pixels.clearRect(0,0,w,h);
    pixels.translate(w*(.5+settings.x),h*(.5+settings.y));
    pixels.rotate(settings.angle*Math.PI/180);
    pixels.scale(settings.zoom,settings.zoom);
    pixels.drawImage(image,-image.width/2,-image.height/2);
    if(settings.strength&&!finished) {
      const data=pixels.getImageData(0,0,w,h);
      const exponent=Math.pow(2,-settings.strength/120);
      const table=Uint8Array.from({length:256},(_,value)=>Math.round(255*Math.pow(value/255,exponent)));
      for(let i=0;i<data.data.length;i+=4) {
        for(let c=0;c<3;c++) data.data[i+c]=table[data.data[i+c]];
      }
      pixels.putImageData(data,0,0);
    }
    if(canvas.width!==w) canvas.width=w;
    if(canvas.height!==h) canvas.height=h;
    context.globalCompositeOperation='copy';
    context.drawImage(scratch,0,0);
    canvas.hidden=false;
    placeholder.hidden=true;
    stage.classList.toggle('picture-zoomed',settings.zoom>1);
    stage.dataset.rotation=String(settings.angle);
    stage.dataset.zoom=String(settings.zoom);
    layout();
  }
  function request() {
    desired=preview(state,settings.mode);
    syncExportButtons();
    if(!desired || desired===published || loading || Date.now()-lastFailure<400) return;
    const url=desired, requestSession=session;
    loading=url;
    fetch(url,{cache:'no-store',signal:AbortSignal.timeout(6000)}).then(response=>{
      if(!response.ok) throw Error('Preview unavailable');
      return response.blob();
    }).then(createImageBitmap).then(image=>{
      if (session!==requestSession || url!==desired) {
        image.close();
        return;
      }
      current?.close();
      current=image;
      published=url;
      draw();
      identifyDisplayedImage();
      syncExportButtons();
      finish?.refresh();
      host.dispatchEvent(new CustomEvent('picture-display',{detail:url}));
    }).catch(()=>{
      // An obsolete request must not throttle the newly selected viewer source.
      if(session===requestSession && desired===url){
        lastFailure=Date.now();
        if(!current)placeholder.textContent='Image preview unavailable';
      }
    }).finally(()=>{
      loading=null;
      if(session!==requestSession || desired!==url) request();
    });
  }
  function identifyDisplayedImage() {
    const rawIdentity=imageIdentity(state);
    const identity=finish?.image()?rawIdentity+' · Photon finish':rawIdentity;
    caption.textContent=identity;
    caption.hidden=!showIdentity || !(current||finish?.image()) || !identity;
    const description=state.description || (state.source==='simulator'?'Simulated observing image':state.source==='indoor'?'Indoor qualification exposure':
      state.source==='native-archive'?'Preserved native telescope stack':state.source==='telescope'?'Native telescope stack':'Integrated astronomical preview');
    canvas.setAttribute('aria-label',description);
  }
  function update(next) {
    if(!next) return;
    const id=next.source==='recorded'||next.independent_stack||preview(next,settings.mode)?next.id:null;
    if(session!==id) {
      session=id;
      lastFailure=0;
      imageBrightness.reset();
      caption.hidden=true;
      published=desired=null;
      current?.close();
      current=null;
      canvas.hidden=true;
      placeholder.hidden=false;
      placeholder.textContent='Waiting for image preview';
      width=height=0;reportedAspect=false;
      layout();
    }
    state=next;
    finish?.setSession(finishSession(next));
    if (current && published===preview(next,settings.mode)) identifyDisplayedImage();
    const onePreview=Boolean(next.recorded_outcome && next.recorded_products?.includes('preview')
      && !next.recorded_products.includes('actual'));
    presets.hidden=modeHelp.hidden=next.source!=='recorded' && !next.independent_stack;
    presets.disabled=onePreview;
    modeHelp.textContent=onePreview?'This earlier run has one saved display preview.':
      'Actual uses a basic stretch. Artistic also softens broad gradients.';
    updateDownloads();
    request();
  }
  function persist() {
    const {mode,strength,angle,zoom,x,y}=settings;
    if(saveView)saveView({mode,strength,angle,zoom,x,y});
    else try{localStorage.setItem(preference,JSON.stringify(settings));}catch{}
    draw();
  }
  function open(value) {
    if(!value) pin.reset();
    menu.hidden=!value;
    trigger.setAttribute('aria-expanded',String(value));
  }
  function action(label, fn) {
    const button=make('button',label);
    button.type='button';
    button.onclick=fn;
    (menu.lastElementChild?.classList.contains('picture-tools')?menu.lastElementChild:menu).append(button);
    return button;
  }
  const resizableWindow=()=>floating||(popout&&window.opener?window:null);
  function fitFloatingWindow() {
    const viewer=resizableWindow();
    if (!viewer) return;
    const [targetWidth,targetHeight]=floatingSize(width/height,viewer,true);
    try {
      viewer.resizeTo(targetWidth+viewer.outerWidth-viewer.innerWidth,
                      targetHeight+viewer.outerHeight-viewer.innerHeight);
    } catch {
      // Browser sizing limits can leave a fitted image within a larger window.
    }
  }
  async function floatFrame() {
    const [initialWidth,initialHeight]=floatingSize(width/height, window);
    try {
      const frameWindow=await window.documentPictureInPicture.requestWindow({
        width:initialWidth,height:initialHeight,preferInitialWindowPlacement:true,
      });
      floating=frameWindow;
      const position=document.createComment('Picture Frame position');
      host.before(position);
      const styles=frameWindow.document.createElement('link');
      styles.rel='stylesheet';
      styles.href=new URL('/picture-frame.css',location.href).href;
      const themes=styles.cloneNode();themes.href=new URL('/themes.css',location.href).href;
      frameWindow.document.documentElement.dataset.theme=document.documentElement.dataset.theme||'deep-space';
      const branding=styles.cloneNode();branding.href=new URL('/branding/starlight.css',location.href).href;
      frameWindow.document.documentElement.style.backgroundColor=
        frameWindow.document.documentElement.dataset.theme==='red-night-vision'?'#100e0d':'#0a1016';
      const stylesReady=Promise.all([themes,branding,styles].map(link=>new Promise((resolve,reject)=>{
        link.addEventListener('load',resolve,{once:true});
        link.addEventListener('error',reject,{once:true});
      })));
      frameWindow.document.head.append(themes,branding,styles);
      try {await stylesReady;}
      catch {frameWindow.close();position.remove();floating=null;return;}
      if (frameWindow.closed) {position.remove();floating=null;return;}
      frameWindow.document.title='Asterielle Picture Frame';
      frameWindow.document.body.className='picture-popout';
      frameWindow.document.body.append(host);
      imageBrightness.bindDocument();
      const syncTheme=new MutationObserver(()=>{
        frameWindow.document.documentElement.dataset.theme=document.documentElement.dataset.theme;
        imageBrightness.reset();
      });
      syncTheme.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
      pin.attach(frameWindow.document);
      popButton.textContent='Pop back';
      floatButton.hidden=true;
      fitButton.hidden=false;
      frameWindow.addEventListener('pagehide',()=>{
        syncTheme.disconnect();
        position.replaceWith(host);
        imageBrightness.bindDocument();
        floating=null;
        popButton.textContent=popout?'Pop back':'Pop out';
        floatButton.hidden=false;
        fitButton.hidden=!resizableWindow();
        open(false);
      },{once:true});
      open(false);
    } catch {
      const previous=menu.querySelector('output');
      if(previous) previous.remove();
      menu.append(make('output','Floating windows are unavailable here. Use the regular pop-out.'));
    }
  }
  function reset() {
    Object.assign(settings,{angle:0,zoom:1,x:0,y:0});
    persist();
    fitFloatingWindow();
  }
  trigger.onclick=()=>open(menu.hidden);
  host.addEventListener('contextmenu',event=>{event.preventDefault();open(true);});
  const top=make('div');
  top.className='picture-menu-top';
  const pin=pinPopover(trigger,menu,{isOpen:()=>!menu.hidden,setOpen:open,additionalTrigger:finishTrigger,insert:button=>top.append(button)});
  menu.append(top);
  const brightnessButton=make('button');
  brightnessButton.type='button';
  menu.append(brightnessButton);
  const imageBrightness=temporaryImageBrightness(host,brightnessButton);
  new MutationObserver(imageBrightness.reset).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  const presets=make('select');
  presets.classList.add('picture-original-tone');
  presets.setAttribute('aria-label','Stack presentation');
  presets.append(new Option('Artistic Live Stack','artistic'),new Option('Actual Live Stack','actual'));
  presets.value=settings.mode;
  presets.onchange=()=>{settings.mode=presets.value;persist();request();};
  top.prepend(presets);
  const modeHelp=make('small','Actual uses a basic stretch. Artistic also softens broad gradients.');
  modeHelp.classList.add('picture-original-tone');
  menu.append(modeHelp);
  const stretch=make('input');
  stretch.type='range';stretch.min=-60;stretch.max=60;stretch.value=settings.strength;
  stretch.setAttribute('aria-label','Display stretch strength');
  const label=make('label','Stretch');
  label.classList.add('picture-original-tone');
  label.append(stretch);menu.append(label);
  stretch.oninput=()=>{settings.strength=Number(stretch.value);persist();};
  finish=photographicFinish({parent:menu,changed(){draw();identifyDisplayedImage();syncExportButtons();},
    originalReady:()=>Boolean(current),openMenu:()=>open(true)});
  const row=()=>{const group=make('div');group.className='picture-tools';menu.append(group);};
  const tool=(text,label,fn)=>{
    const button=action(text,fn);
    button.setAttribute('aria-label',label);
    button.title=label;
    return button;
  };
  row();
  action('Auto stretch',()=>{stretch.value=settings.strength=0;persist();}).classList.add('picture-original-tone');
  row();
  for(const [symbol,name,delta] of [['↶','Rotate left',270],['↷','Rotate right',90]]) {
    tool(symbol,name,()=>{settings.angle=(settings.angle+delta)%360; settings.x=settings.y=0;persist();fitFloatingWindow();});
  }
  tool('+','Zoom in',()=>{settings.zoom=Math.min(5,settings.zoom*1.35);persist();});
  tool('−','Zoom out',()=>{settings.zoom=Math.max(1,settings.zoom/1.35);if(settings.zoom===1)settings.x=settings.y=0;persist();});
  action('Fit to view',reset).setAttribute('aria-label','Fit / reset');
  stage.addEventListener('keydown',event=>{
    const direction={ArrowLeft:[1,0],ArrowRight:[-1,0],ArrowUp:[0,1],ArrowDown:[0,-1]}[event.key];
    if(!direction||settings.zoom===1)return;
    event.preventDefault();
    const bound=(settings.zoom-1)/2;
    settings.x=Math.max(-bound,Math.min(bound,settings.x+.04*direction[0]));
    settings.y=Math.max(-bound,Math.min(bound,settings.y+.04*direction[1]));
    persist();
  });
  stage.onpointerdown=event=>{
    if(settings.zoom===1||event.button!==0) return;
    stage.setPointerCapture(event.pointerId);
    let x=event.clientX, y=event.clientY;
    stage.onpointermove=move=>{
      const bound=(settings.zoom-1)/2;
      settings.x=Math.max(-bound,Math.min(bound,settings.x+(move.clientX-x)/stage.clientWidth));
      settings.y=Math.max(-bound,Math.min(bound,settings.y+(move.clientY-y)/stage.clientHeight));
      x=move.clientX;y=move.clientY;
      draw();
    };
    stage.onlostpointercapture=()=>{stage.onpointermove=null;persist();};
  };
  const sharing=make('details'),sharingTools=make('div');
  sharing.className='picture-share';
  sharingTools.className='picture-exports';
  sharing.append(make('summary','Export image'),sharingTools);
  menu.append(sharing);
  function safeStem(value){
    return String(value||'').normalize('NFKD').replace(/[^a-zA-Z0-9]+/g,'-').replace(/^-|-$/g,'').slice(0,70);
  }
  function filename(ext){
    const supplied=state?.filename?.replace(/\.[^.]+$/,'');
    const name=safeStem(supplied||state?.name||state?.observing_target?.name||state?.target?.name||
      (state?.source==='simulator'?'Simulator':'Asterielle-image'));
    const mode=(state?.source==='recorded'||state?.independent_stack)?(presets.disabled?'display':settings.mode):
      state?.source==='native-archive'?'native-display':'display';
    const date=supplied?null:state?.acquired||null;
    const tag=!supplied&&/^[a-f0-9]{32}$/.test(state?.id)?state.id.slice(0,8):null;
    return [name||'Asterielle-image',imageProvenance(state).token,date,tag,mode].filter(Boolean).join('-')+'.'+ext;
  }
  function download(blob,name){
    const url=URL.createObjectURL(blob),link=make('a');
    link.href=url;link.download=name;link.click();
    setTimeout(()=>URL.revokeObjectURL(url),5000);
  }
  function presentation(type,ext){
    if(finish.image()){
      if(type==='image/jpeg')finish.export();
      else finish.notice();
      return;
    }
    if(!current||desired!==published)return;
    const name=filename(ext);
    const provenance=imageProvenance(state);
    canvas.toBlob(async blob=>{
      if(blob)download(provenance.token?await annotatePresentation(blob,provenance.label):blob,name);
    },type,type==='image/jpeg' ? .95 : undefined);
  }
  function exportButton(label,fn){
    const button=make('button',label);
    button.type='button';button.onclick=fn;
    sharingTools.append(button);
    return button;
  }
  const jpeg=exportButton('JPEG — Share Image',()=>presentation('image/jpeg','jpg'));
  const png=exportButton('PNG — Lossless Image',()=>presentation('image/png','png'));
  function syncExportButtons(){
    const shown=Boolean(current&&desired===published);
    jpeg.disabled=!shown||Boolean(finish?.image());
    png.disabled=jpeg.disabled;
  }
  const fileOptions=make('div');fileOptions.className='picture-file-exports';
  sharingTools.append(fileOptions);
  let lastDownloads='';
  function updateDownloads(){
    const signature=JSON.stringify([state?.downloads,state?.metadata]);
    if(signature===lastDownloads)return;
    lastDownloads=signature;
    const links=(state?.downloads||[]).map(file=>{
      const link=make('a',file.label);link.href=file.url;link.download='';return link;
    });
    if(state?.metadata){
      const button=make('button','Metadata');
      button.type='button';
      button.onclick=saveMetadata;
      links.push(button);
    }
    fileOptions.replaceChildren(...links);
  }
  function saveMetadata(){
    if(state?.metadata)download(new Blob([JSON.stringify(state.metadata,null,2)+'\n'],{type:'application/json'}),filename('json'));
  }
  function detach(){
    const key=binding?.()||state?.archive||archive;
    detached=openPictureFrame(key,width/height,settings);
  }
  row();
  const popButton=action(popout?'Pop back':'Pop out',()=>{
    if(floating)floating.close();
    else if(!popout)detach();
    else {
      if(window.opener&&!window.opener.closed){window.opener.focus();window.close();}
      else location.assign('/observe');
    }
    open(false);
  });
  const floatButton=action('Float',floatFrame);
  floatButton.title='Float without address bar';
  floatButton.setAttribute('aria-label',floatButton.title);
  floatButton.hidden=!window.documentPictureInPicture;
  if(menuExtras)menu.append(menuExtras);
  const fitButton=action('Fit window to image',()=>{fitFloatingWindow();open(false);});
  fitButton.hidden=!resizableWindow();
  window.addEventListener('message',event=>{
    if(!detached||event.source!==detached||event.origin!==location.origin||event.data?.kind!=='asterielle-picture-view')return;
    const next=event.data.view;
    if(!next||!['actual','artistic'].includes(next.mode)||!Number.isFinite(next.strength)
        ||next.strength< -60||next.strength>60||![0,90,180,270].includes(next.angle)
        ||!Number.isFinite(next.zoom)||next.zoom<1||next.zoom>5
        ||![next.x,next.y].every(v=>Number.isFinite(v)&&Math.abs(v)<=2))return;
    // A changed binding must not inherit later edits from an older detached view.
    if(event.data.binding!==(binding?.()||state?.archive||archive||'follow'))return;
    Object.assign(settings,next);presets.value=settings.mode;stretch.value=settings.strength;
    persist();request();
  });
  window.addEventListener('storage', event=>{
    if(saveView||event.key!==preference || !event.newValue) return;
    try {
      const saved=JSON.parse(event.newValue);
      if(!['actual','artistic'].includes(saved.mode)) return;
      Object.assign(settings,saveView?{mode:saved.mode,strength:saved.strength}:saved);
      presets.value=settings.mode;
      stretch.value=settings.strength;
      draw();
      request();
    } catch {}
  });
  layout();
  syncExportButtons();
  return {update,detach,finishPhoto:finish.open,saveMetadata,savePresentation(format){if(format==='jpeg')presentation('image/jpeg','jpg');else if(format==='png')presentation('image/png','png');}};
}

export function openPictureFrame(archive=null, aspect=9/16, view=null) {
  const key='asterielle.picture-archive';
  try {
    if(view)sessionStorage.setItem('asterielle.picture-window-view',JSON.stringify(view));
    else sessionStorage.removeItem('asterielle.picture-window-view');
    if(archive) sessionStorage.setItem(key,archive);
    else sessionStorage.removeItem(key);
  } catch {}
  aspect=Number.isFinite(aspect)&&aspect>0?aspect:9/16;
  const height=Math.min(screen.availHeight*.85, (screen.availWidth-30)/aspect);
  const width=Math.round(height*aspect);
  const popupHeight=Math.round(height);
  const opened=window.open('/picture-frame','_blank',`popup,width=${width},height=${popupHeight}`);
  if(opened)opened.focus();
  else window.location.assign('/picture-frame');
  return opened;
}

function floatingSize(aspect, browser, useCurrentSize=false) {
  const screen=browser.screen;
  const border=10;
  const idealHeight=useCurrentSize?Math.max(browser.innerHeight-border,(browser.innerWidth-border)/aspect):
    Math.round(screen.availHeight*.55)-border;
  // Chromium can enforce a roughly 240px minimum window width. Request the
  // corresponding portrait height first so a width clamp won't add side bars.
  const minimumHeight=(240-border)/aspect;
  const maximumHeight=Math.min(screen.availHeight-border-40,(screen.availWidth-border-20)/aspect);
  const imageHeight=Math.min(maximumHeight,Math.max(idealHeight,minimumHeight));
  return [Math.round(imageHeight*aspect)+border,Math.round(imageHeight)+border];
}

// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sessionFetch} from '/browser-session.js';

const defaults=Object.freeze({
  background:0, contrast:1, warmth:0, saturation:1.05, highlights:.2, denoise:.2, stars:1, clean_edges:true, look:'adaptive', gradient:.72, palette:'natural', palette_balance:0,
});
const ranges=[
  ['background','Background',-1,1],
  ['contrast','Contrast',.55,1.6],
  ['warmth','Warmth',-1,1],
  ['saturation','Saturation',0,1.65],
  ['palette_balance','Cool emphasis',-1,1],
  ['highlights','Highlight restraint',0,1],
  ['denoise','Noise reduction',0,.35],
  ['gradient','Gradient correction',0,1],
  ['stars','Star reduction',0,1],
];

export function finishSession(state) {
  return (state?.recorded_outcome==='completed' && /^[0-9a-f]{32}$/.test(state?.id||'')
    && state.recorded_products?.includes('fits') ? state.id : null);
}

export function photographicFinish({parent, changed, originalReady, openMenu}) {
  const doc=parent.ownerDocument;
  function node(tag,text=''){
    const element=doc.createElement(tag);
    element.textContent=text;
    return element;
  }
  function button(text,action){
    const element=node('button',text);
    element.type='button';
    element.addEventListener('click',action);
    return element;
  }
  const panel=node('details');
  panel.className='photographic-finish';
  panel.hidden=true;
  panel.append(node('summary','Finish photograph'));
  const content=node('div');
  content.className='photographic-adjustments';
  const hint=node('small','Automatic finish uses the saved stack. Gradient correction applies only when the sky samples support it. Star reduction restores the full stellar contribution at Original.');
  const previewHint=node('small','Bright stars can look stronger in the preview than in the full-size JPEG.');
  const status=node('output');
  status.setAttribute('role','status');
  const settings={...defaults}, elements=new Map();
  let session=null, picture=null, showingOriginal=false, requested=0, rendered=-1;
  let timer=null, pending=false, exporting=false, revision=null, starCount=null;
  let csrf=null, skyTilt=null, paletteAvailability=null, paletteState=null;
  function sync() {
    compare.textContent=showingOriginal?'Show finish':'Compare original';
    compare.disabled=!picture||(!showingOriginal&&!originalReady());
    save.disabled=exporting||showingOriginal||!session||rendered!==requested||!revision;
    for(const [key,input] of elements){
      if(key==='look')input.value=settings[key];
      else if(key==='palette'){
        input.value=settings.palette;
        for(const option of input.options){
          option.disabled=option.value!=='natural' &&
            (paletteAvailability!=='available' || settings.look==='classic');
        }
      }else if(key==='clean_edges')input.checked=settings[key];
      else {
        const value=key==='stars'?1-settings.stars:settings[key];
        const readout=key==='stars'?(value===0?'Original':value===1?'Maximum':Math.round(value*100)+'%'):value.toFixed(2);
        if(key==='gradient')input.disabled=settings.look==='classic';
        if(key==='palette_balance')input.parentElement.hidden=settings.palette==='natural';
        input.value=value.toFixed(2);
        input.nextElementSibling.value=readout;
        input.setAttribute('aria-valuetext',readout);
      }
    }
    paletteHint.textContent=settings.look==='classic'?'Artistic palettes use Automatic finishing.':
      paletteAvailability==='available'?'Artistic colour from recorded RGB. The palettes do not isolate emission lines.':
      paletteAvailability?'Artistic palettes require a saved LP-filter integration.':'';
  }
  for(const [key,name,min,max] of ranges) {
    const row=node('label',name);
    const control=node('input');
    control.type='range';control.min=min;control.max=max;control.step='.01';control.value=key==='stars'?'0':String(settings[key]);
    const readout=node('output');
    row.append(control,readout);
    content.append(row);elements.set(key,control);
    control.addEventListener('input',()=>{
      const value=Number(control.value);
      settings[key]=key==='stars'?1-value:value;
      adjust(key==='stars'&&value===0?0:145);
    });
  }
  const look=node('select');
  for(const [value,label] of [['adaptive','Automatic'],['classic','Classic (Alpha.4)']]){
    const option=node('option',label);
    option.value=value;look.append(option);
  }
  const lookLabel=node('label','Finishing style');
  lookLabel.className='photographic-preset';
  lookLabel.append(look);
  look.addEventListener('change',()=>{
    settings.look=look.value;
    if(settings.look==='classic')settings.palette='natural';
    adjust(0);
  });
  content.prepend(lookLabel);elements.set('look',look);
  const palette=node('select');
  for(const [value,label] of [['natural','Natural'],['hoo','HOO-inspired'],['sho','Artistic SHO-inspired']]){
    const option=node('option',label);option.value=value;palette.append(option);
  }
  const paletteLabel=node('label','Palette');
  paletteLabel.className='photographic-preset';
  paletteLabel.append(palette);
  const paletteHint=node('small');
  lookLabel.after(paletteLabel,paletteHint);
  palette.addEventListener('change',()=>{settings.palette=palette.value;adjust(0);});
  elements.set('palette',palette);

  const edges=node('input');
  edges.type='checkbox';edges.checked=defaults.clean_edges;
  const edgeLabel=node('label','Crop to supported edges');edgeLabel.className='photographic-edge-toggle';
  edgeLabel.prepend(edges);content.append(edgeLabel);
  edges.addEventListener('change',()=>{settings.clean_edges=edges.checked;adjust();});
  elements.set('clean_edges',edges);
  const actions=node('div');
  actions.className='picture-tools';
  const compare=button('Compare original',()=>{
    showingOriginal=!showingOriginal;status.textContent=showingOriginal?'Original saved presentation':readyMessage();
    changed();sync();
  });
  const retry=button('Apply finish',()=>adjust(0));
  const reset=button('Reset finish',()=>{
    Object.assign(settings,defaults);
    ++requested;clearTimeout(timer);
    if(picture)picture.close();
    picture=null;showingOriginal=true;revision=null;
    status.textContent='Original saved presentation. Apply finish to start again.';
    changed();sync();
  });
  const save=button('Export finished JPEG',()=>saveImage());
  actions.append(compare,reset,retry,save);
  panel.append(actions,status,previewHint,hint,content);
  parent.append(panel);

  function readyMessage() {
    if(settings.palette!=='natural'){
      if(paletteState==='insufficient-colour')return 'Finish ready · signal too weak for palette colour';
      if(paletteState==='limited-cool')return 'Finish ready · limited cool-channel evidence';
    }
    if(settings.stars!==1&&starCount===0)return 'Finish ready · no eligible stellar profiles found';
    if(settings.look==='adaptive'&&settings.gradient>0&&skyTilt){
      if(skyTilt==='bounded-tilt')return 'Finish ready · bounded gradient correction applied';
      if(skyTilt!=='no-material-tilt')return 'Finish ready · sky evidence left the gradient unchanged';
    }
    return 'Finish ready';
  }
  async function token(signal) {
    if (!csrf) {
      const response=await sessionFetch('/api/settings/v1',{cache:'no-store',signal});
      if(!response.ok)throw Error('Could not check the observatory connection.');
      csrf=(await response.json()).csrf_token;
    }
    return csrf;
  }
  async function send(action,key,snapshot,signal,source=null) {
    const value=await token(signal);
    const response=await sessionFetch('/api/finish/v1',{
      method:'POST',cache:'no-store',signal,
      headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':value},
      body:JSON.stringify({session:key,action,settings:snapshot,revision:source}),
    });
    if(!response.ok){
      const message=await response.json().catch(()=>null);
      throw Error(message?.error||'The finish could not be prepared.');
    }
    return response;
  }
  function adjust(delay=145) {
    if(!session)return;
    showingOriginal=false;
    ++requested;clearTimeout(timer);
    status.textContent=settings.stars!==1&&starCount===null?'Estimating stellar profiles. The first adjustment can take longer on slower hardware…':'Preparing finish…';
    sync();
    timer=setTimeout(render,delay);
  }
  async function render() {
    clearTimeout(timer);
    if(pending||exporting||!session||!panel.open||showingOriginal)return;
    pending=true;
    const turn=requested, key=session;
    // Let the one admitted server job finish. Aborting the fetch would
    // discard its reply while the server still holds the worker.
    const signal=AbortSignal.timeout(120000);
    try {
      const response=await send('preview',key,{...settings},signal);
      const result=await createImageBitmap(await response.blob());
      if(signal.aborted||requested!==turn||session!==key){result.close();return;}
      picture?.close();picture=result;rendered=turn;
      revision=response.headers.get('X-Asterielle-Finish-Revision');
      skyTilt=response.headers.get('X-Asterielle-Sky-Tilt');
      paletteAvailability=response.headers.get('X-Asterielle-Palette-Availability');
      paletteState=response.headers.get('X-Asterielle-Palette-State');
      if(settings.stars!==1)starCount=Number(response.headers.get('X-Asterielle-Stellar-Cores'));
      status.textContent=showingOriginal?'Original saved presentation':readyMessage();
      changed();
    } catch(error) {
      if(session===key&&requested===turn)status.textContent=error.name==='TimeoutError'?
        'Preview timed out. Apply finish to try again.':error.message;
    } finally {
      pending=false;
      sync();
      if(turn!==requested&&session&&!showingOriginal)timer=setTimeout(render,100);
    }
  }
  async function saveImage() {
    if(save.disabled||!picture||showingOriginal)return;
    const turn=requested,key=session,source=revision;
    exporting=true;
    // The prepared model may expire between preview and export.
    const signal=AbortSignal.timeout(120000);
    status.textContent='Rendering full-size JPEG…';
    sync();
    try {
      const response=await send('export',key,{...settings},signal,source);
      const blob=await response.blob();
      if(key!==session||turn!==requested||signal.aborted)return;
      const filename=/filename="([A-Za-z0-9.-]+)"/.exec(response.headers.get('Content-Disposition')||'')?.[1]||
        'Asterielle-photon-finish.jpg';
      const url=URL.createObjectURL(blob),link=node('a');
      link.href=url;link.download=filename;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),5000);
      status.textContent='Finished JPEG downloaded.';
    } catch(error) {
      if(key===session&&turn===requested)status.textContent=error.name==='TimeoutError'?
        'Export timed out. The saved stack is available.':error.message;
    } finally {
      exporting=false;
      sync();
      if(turn!==requested&&session&&!showingOriginal)timer=setTimeout(render,100);
    }
  }
  panel.addEventListener('toggle',()=>{
    if(panel.open&&session&&!picture&&!showingOriginal)adjust(0);
  });
  return {
    setSession(key){
      if(key===session)return;
      const hadPicture=Boolean(picture);
      clearTimeout(timer);
      ++requested;
      picture?.close();picture=null;session=key;rendered=-1;revision=null;starCount=null;
      showingOriginal=false;skyTilt=null;paletteAvailability=null;paletteState=null;panel.open=false;panel.hidden=!session;status.textContent='';
      Object.assign(settings,defaults);
      sync();
      if(hadPicture)changed();
    },
    open(){
      if(!session)return;
      openMenu();
      panel.open=true;
      panel.scrollIntoView({block:'nearest'});
      panel.querySelector('summary').focus({preventScroll:true});
    },
    refresh:sync,
    image(){return showingOriginal?null:picture;},
    export:saveImage,
    notice(){
      status.textContent='Use Export finished JPEG for this presentation, or Compare original for the saved view.';
      openMenu();panel.open=true;
    },
  };
}

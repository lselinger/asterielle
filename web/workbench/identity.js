// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {pinDetails} from '/observatory-preferences.js';
import {instrumentIcon as sharedIcon} from '/instrument.js';
/* Shared approved identity. Context-specific presentation; no device transport. */
import {toolFor} from './layout.js';
import {SPOTLIGHTS,catalogueSpotlight} from './identity-catalogue.js';
const NS='http://www.w3.org/2000/svg',KEY='openseestar.cosmic-identity.v1';
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;};
function shape(tag,attrs){const n=document.createElementNS(NS,tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,v);return n;}
export const CONCEPTS={current:{name:'01 · Galactic Current',note:'An atmospheric header and rail with a shared edge.'},meridian:{name:'02 · Meridian',note:'A split optical aperture and measured S-curve. An engineered flight-deck spine with precise registration marks.'},ribbon:{name:'03 · Orbital Ribbon',note:'Two interwoven observing arcs around an open core. A light, suspended rail and sweeping orbital horizon.'}};
// Use the same observatory tiles as the application navigation.
const WORKBENCH_SYMBOLS={preview:'layers',notes:'sessions',remote:'alignment','live-camera':'camera',catalogue:'galaxy',equipment:'mount',targets:'targets','photographic-project':'layers'};
export function instrumentIcon(id,theme=document.documentElement.dataset.theme){
 const icon=sharedIcon(WORKBENCH_SYMBOLS[id]||id,{tile:true});
 icon.classList.add('instrument-glyph');
 icon.dataset.instrument=id;
 icon.dataset.dialect=theme;
 return icon;
}
// Original decorative geometry, not a sky model or a telescope observation.
function environmentLayer(){
 const layer=el('div','identity-environment');layer.setAttribute('aria-hidden','true');
 const viewport=el('div','bridge-viewport'),art=el('img','cinematic-art');art.alt='';art.decoding='async';layer.append(viewport,art);
 const bridge=shape('svg',{viewBox:'0 0 1600 1000',preserveAspectRatio:'none',class:'bridge-architecture',focusable:'false'});
 for(const [d,cls]of [
  ['M0 112H1600L1480 150H120L0 112Z M0 112 120 150 225 380 150 460 0 200Z M1600 112 1480 150 1375 380 1450 460 1600 200Z','bridge-rib'],
  ['M120 150H1480L1375 380H225Z','viewport-edge'],
  ['M150 460 225 380H1375L1450 460 M0 980 260 820H1340L1600 980','bridge-seam'],
  ['M45 175 120 340 M1555 175 1480 340 M285 130H650 M950 130H1315','bridge-light'],
  ['M0 630 100 680V1000H0Z M1600 630 1500 680V1000H1600Z','bridge-rib']])bridge.append(shape('path',{d,class:cls}));
 const projection=shape('svg',{viewBox:'0 0 1600 1000',preserveAspectRatio:'xMidYMid slice',class:'celestial-environment',focusable:'false'});
 for(const [cx,cy,rx,ry]of [[950,280,620,260],[950,280,620,150],[950,280,620,60],[950,280,240,260],[950,280,440,260],[800,880,710,135],[800,880,520,90]])projection.append(shape('ellipse',{cx,cy,rx,ry}));
 projection.append(shape('path',{d:'M330 280H1570M950 20V540M150 950 950 280 1450 950M0 880H1600',class:'projection-axis'}));
 for(const [cx,cy]of [[520,130],[1400,160],[1120,525],[420,720]]){projection.append(shape('circle',{cx,cy,r:7,class:'projection-node'}));}
 for(const [theme,paths]of Object.entries({
  'deep-space':['M45 800C-130 100 450-220 880 30M1510 950C1790 220 1440-140 1130 20','M40 820Q800 1100 1560 820M170 910Q800 1030 1430 910','M1180 180c-160-100-390 60-330 140s330 5 270-60-190 10-150 50'],
  'mission-control':['M190 100H1490L1360 340H290Z','M220 100 315 340M740 100 710 340M1210 100 1130 340','M0 820H1600M0 840H1600M80 100v640m1440-640v640'],
  'red-night-vision':['M35 800V320C35 0 1565 0 1565 320V800','M80 490 260 480 370 500 610 465 840 490 1060 460 1260 480 1450 440 1560 460','M80 850Q800 1030 1520 850M80 870Q800 1050 1520 870']
 })){
  const scene=shape('svg',{viewBox:'0 0 1600 1000',preserveAspectRatio:'xMidYMid slice',class:'minimal-observatory '+theme+'-environment',focusable:'false'});
  for(const d of paths)scene.append(shape('path',{d}));layer.append(scene);
 }
 layer.append(bridge,projection);document.body.prepend(layer);
}
export function installIdentity({production=false,page=false}={}){
 const preferenceKey=production?'openseestar.workbench.identity.v1':KEY;
 document.body.classList.add('cosmic-lab');environmentLayer();
 const themePicker=document.getElementById(page?'theme-select':'theme');themePicker.querySelector('[value=starship]').textContent='Starship';const holo=el('option','',production?'Holodeck':'Holodeck · Lab study');holo.value='holodeck';if(!themePicker.querySelector('[value=holodeck]'))themePicker.append(holo);const requested=new URLSearchParams(location.search).get('identity');let concept=requested in CONCEPTS?requested:'current';
 if(!(requested in CONCEPTS))try{const saved=localStorage.getItem(preferenceKey);if(saved in CONCEPTS)concept=saved;}catch{}
 let active='weather',hour=0,timer=null,disabled=false,paintedTheme=null;
 let catalogue=null,catalogueNodes=null;const heldPointers=new Set();
 const backgroundKey=preferenceKey+'.backgrounds',backgrounds={'deep-space':production?'illustrated':'minimal','mission-control':'minimal','red-night-vision':'minimal',starship:production?'illustrated':'minimal',holodeck:production?'illustrated':'minimal'};
 try{const saved=JSON.parse(localStorage.getItem(backgroundKey));for(const t of Object.keys(backgrounds))if(['minimal','illustrated'].includes(saved?.[t]))backgrounds[t]=saved[t];}catch{}
 const treatment=el('label','identity-background-choice','Background treatment '),background=el('select');background.id='identity-background';background.setAttribute('aria-label','Background treatment for this theme');
 for(const [value,label]of [['minimal','Minimal · CSS / SVG'],['illustrated','Illustrated · cinematic artwork']]){const option=el('option','',label);option.value=value;background.append(option);}treatment.append(background);
 const backgroundNote=el('p','identity-background-note','Decorative concept art only · no live sky, interactive controls or telemetry in the background.');
 background.onchange=()=>{const theme=document.documentElement.dataset.theme;if(Object.hasOwn(backgrounds,theme)){backgrounds[theme]=background.value;try{localStorage.setItem(backgroundKey,JSON.stringify(backgrounds));}catch{backgroundNote.textContent='Background preference could not be saved; this selection is temporary.';}paint(theme);}};
 const art=document.querySelector('.cinematic-art');art.onerror=()=>{document.documentElement.dataset.identityBackground='minimal';backgroundNote.textContent='Artwork unavailable · showing the minimal environment.';};

 const opacityKey=preferenceKey+'.panel-opacity',legacyWidgetKey=preferenceKey+'.widget-opacity',widgetKey=legacyWidgetKey+(production?'.equipment':''),opacities={},widgetOpacities={},opacityDefaults={'deep-space':88,'mission-control':94,'red-night-vision':97,starship:90,holodeck:80};
 const validOpacity=v=>Number.isInteger(v)&&v>=25&&v<=100;
 try{const saved=JSON.parse(localStorage.getItem(opacityKey));for(const t of Object.keys(backgrounds))if(validOpacity(saved?.[t]))opacities[t]=saved[t];}catch{}
 try{const saved=JSON.parse(localStorage.getItem(widgetKey)||(production?localStorage.getItem(legacyWidgetKey):null));for(const t of Object.keys(backgrounds))for(const id of Object.keys(saved?.[t]||{}))if(toolFor(id)&&validOpacity(saved?.[t]?.[id]))(widgetOpacities[t]??={})[id]=saved[t][id];}catch{}
 if(production){
  for(const overrides of Object.values(widgetOpacities)){
   if(!Object.hasOwn(overrides,'equipment')&&validOpacity(overrides.telescope))overrides.equipment=overrides.telescope;
   delete overrides.telescope;
  }
 }
 const opacityLabel=el('label','identity-opacity-label','Panel opacity'),opacity=el('input'),opacityValue=el('output'),opacityReset=el('button','identity-opacity-reset','Use theme default'),opacityHelp=el('p','identity-opacity-help','Lower = more background. Text and controls stay solid. Image and chart viewing areas stay opaque. Individual overrides are in each panel’s layout menu.');
 opacity.id='identity-panel-opacity';opacity.type='range';opacity.min='25';opacity.max='100';opacity.step='1';opacityLabel.htmlFor=opacity.id;opacityValue.htmlFor=opacity.id;opacityReset.type='button';
 function applyOpacity(){
  const theme=document.documentElement.dataset.theme,value=opacities[theme]??opacityDefaults[theme]??90;document.body.dataset.panelOpacity=String(value);document.body.style.setProperty('--instrument-opacity',value+'%');opacity.value=String(value);opacityValue.textContent=value+'%'+(opacities[theme]===undefined?' · theme default':'');opacityReset.disabled=opacities[theme]===undefined;
  for(const card of document.querySelectorAll('.lab-panel[data-tool]')){
   const id=card.dataset.tool,menu=card.querySelector('.layout-menu .menu');if(!menu)continue;
   if(!menu.querySelector('.widget-opacity-controls')){
    const group=el('div','widget-opacity-controls'),label=el('label','','Panel opacity'),range=el('input'),out=el('output'),reset=el('button','','Use theme / global setting');range.type='range';range.min='25';range.max='100';range.step='1';range.id='widget-opacity-'+id;label.htmlFor=range.id;range.setAttribute('aria-label',card.getAttribute('aria-label')+' panel opacity');out.htmlFor=range.id;reset.type='button';
    range.oninput=()=>{(widgetOpacities[document.documentElement.dataset.theme]??={})[id]=Number(range.value);applyOpacity();};range.onchange=saveOpacity;
    reset.onclick=e=>{e.stopPropagation();delete (widgetOpacities[document.documentElement.dataset.theme]??={})[id];saveOpacity();applyOpacity();};group.append(label,range,out,reset);menu.append(group);
   }
   const override=widgetOpacities[theme]?.[id],group=menu.querySelector('.widget-opacity-controls');card.style.setProperty('--widget-opacity',(override??value)+'%');card.toggleAttribute('data-opacity-override',override!==undefined);group.querySelector('input').value=String(override??value);group.querySelector('output').textContent=(override??value)+'%'+(override===undefined?' · inherited':' · override');group.querySelector('button').disabled=override===undefined;
  }
 }
 function saveOpacity(){try{localStorage.setItem(opacityKey,JSON.stringify(opacities));localStorage.setItem(widgetKey,JSON.stringify(widgetOpacities));}catch{opacityHelp.textContent='Preference could not be saved; this change is temporary. Image pixels are unaffected.';}}
 opacity.oninput=()=>{opacities[document.documentElement.dataset.theme]=Number(opacity.value);applyOpacity();};opacity.onchange=saveOpacity;
 opacityReset.onclick=()=>{delete opacities[document.documentElement.dataset.theme];saveOpacity();applyOpacity();};
 const brand=document.querySelector('.lab-brand'),word=el('span','identity-wordmark'),mark=el('img','starlight-mark');
 mark.src='/branding/wordmark.webp';mark.width=780;mark.height=208;mark.alt='Asterielle · Beyond Light & Sky';
 word.append(mark);brand.replaceChildren(word);brand.setAttribute('aria-label','Asterielle home');brand.href=production?'/':'/?identity';
 const status=document.querySelector('.lab-status');status.classList.add('identity-status');
 const review=el('section','identity-review identity-brand-review'),eyebrow=el('p','eyebrow','COSMIC IDENTITY · EXPLORATION, NOT A PRODUCTION DESIGN'),title=el('h2','','Galactic Current · four instrument dialects.'),controls=el('div','identity-controls'),picker=el('div','identity-concepts');picker.setAttribute('role','group');picker.setAttribute('aria-label','Shell and brand concepts');
 const note=el('p','identity-concept-note');note.setAttribute('role','status');
 for(const [id,c]of Object.entries(CONCEPTS)){const b=el('button','',c.name);b.type='button';b.dataset.conceptChoice=id;b.onclick=()=>{concept=id;try{localStorage.setItem(preferenceKey,id);}catch{}paint(document.documentElement.dataset.theme);};picker.append(b);}
 const settings=el('details','identity-options'),summary=el('summary','','Review controls & factual sources'),stateLabel=el('label'),sample=el('input');sample.type='checkbox';sample.id='identity-disabled';stateLabel.append(sample,document.createTextNode(' Demonstrate Session Notes unavailable (Lab fixture only)'));sample.onchange=()=>{disabled=sample.checked;paint(document.documentElement.dataset.theme);};
 const rotateLabel=el('label'),rotate=el('input');rotate.type='checkbox';rotate.id='identity-rotate';rotateLabel.append(rotate,document.createTextNode(production?' Random catalogue spotlight · every 25 s when idle':' Rotate offline catalogue spotlight every 30 seconds'));
 const rotationKey=preferenceKey+'.spotlight.v1';
 if(production){
  catalogue=catalogueSpotlight({active:()=>!document.hidden&&document.documentElement.dataset.theme==='deep-space'&&!heldPointers.size&&!status.matches(':hover,:focus-within'),onChange:()=>{if(document.documentElement.dataset.theme==='deep-space')paintStatus('deep-space');}});
  try{rotate.checked=localStorage.getItem(rotationKey)==='random';}catch{}
  catalogue.setEnabled(rotate.checked);
  timer=setInterval(()=>catalogue.tick(),1000);
  const interact=()=>catalogue.interact();
  document.addEventListener('pointerdown',e=>{heldPointers.add(e.pointerId);interact();},{passive:true});
  for(const kind of ['pointerup','pointercancel'])document.addEventListener(kind,e=>{heldPointers.delete(e.pointerId);interact();},{passive:true});
  for(const kind of ['pointermove','keydown','wheel','focusin','focusout'])document.addEventListener(kind,interact,{passive:true});
  window.addEventListener('blur',()=>{heldPointers.clear();interact();});
  window.addEventListener('focus',interact);document.addEventListener('visibilitychange',interact);
  window.addEventListener('pagehide',()=>{clearInterval(timer);catalogue.dispose();},{once:true});
 }
 rotate.onchange=()=>{
  if(production){catalogue.setEnabled(rotate.checked);try{localStorage.setItem(rotationKey,rotate.checked?'random':'off');}catch{}}
  else{if(timer)clearInterval(timer);timer=rotate.checked?setInterval(()=>{if(!document.hidden&&document.documentElement.dataset.theme==='deep-space'){hour=(hour+1)%SPOTLIGHTS.length;paintStatus('deep-space');}},30000):null;}
 };
 settings.append(summary,stateLabel,rotateLabel,el('p','','Spotlights are factual projections of the existing offline catalogue: OpenNGC and its existing source attributions (CC BY-SA 4.0 / per-source terms). They are not telescope targets, visibility recommendations or observations. Header telemetry is unavailable in this isolated Lab; no real device connection is made.'),el('p','','Sidebar: an accent dot marks an instrument on the workbench; the illuminated path marks the focused instrument. Hover and keyboard focus are distinct. Disabled-state demonstration is optional and changes no capabilities.'));
 for(const helper of document.querySelectorAll('.help,.wx-review'))settings.append(helper);
 const appearance=el('details','identity-appearance'),appearanceSummary=el('summary','','Appearance'),appearanceBody=el('div','identity-appearance-body'),headerSettings=el('div','identity-header-settings');
 appearanceSummary.setAttribute('aria-label','Appearance settings');appearanceBody.append(treatment,backgroundNote,opacityLabel,opacity,opacityValue,opacityHelp,opacityReset);appearance.append(appearanceSummary,appearanceBody);if(production)appearanceBody.append(rotateLabel,el('p','identity-rotation-help','Pauses during interaction; resumes after 60 seconds idle. Catalogue references only, not observations.'));
 const environmentLabel=themePicker.closest('label');environmentLabel.before(headerSettings);headerSettings.append(environmentLabel,appearance);
 pinDetails(appearance,appearanceBody,document.getElementById('settings-appearance'));
 controls.append(picker);review.append(eyebrow,title,controls,note,settings);const heading=document.querySelector('.workbench-heading');if(heading)heading.after(review);else (document.querySelector('main')||document.body).append(review);if(production){review.hidden=true;for(const helper of review.querySelectorAll('.help'))appearanceBody.append(helper);}
 document.addEventListener('focusin',e=>{const id=e.target.closest('[data-tool-choice]')?.dataset.toolChoice||e.target.closest('[data-tool]')?.dataset.tool;if(id){active=id;paintStates();}});
 function paintStates(){const focused=document.activeElement;active=focused?.closest('[data-tool-choice]')?.dataset.toolChoice||focused?.closest('[data-tool]')?.dataset.tool||active;for(const b of document.querySelectorAll('.tool-rail [data-tool-choice]')){b.setAttribute('aria-current',String(b.dataset.toolChoice===active));b.disabled=disabled&&b.dataset.toolChoice==='notes';}}
 function paintCatalogue(){
  if(!catalogueNodes){
   const category=el('span','identity-status-label'),name=el('a','identity-status-value'),detail=el('span','identity-status-context'),arrows=el('div','identity-catalogue-arrows');
   const previous=el('button','identity-next','‹'),next=el('button','identity-next','›'),retry=el('button','identity-catalogue-retry','Retry');
   for(const [button,delta,label]of [[previous,-1,'Previous'],[next,1,'Next']]){button.type='button';button.setAttribute('aria-label',label+' offline catalogue object; no telescope action');button.onclick=()=>{const origin=document.activeElement;Promise.resolve(catalogue.step(delta)).finally(()=>{if(origin===button&&document.activeElement===document.body&&button.isConnected&&!button.disabled)button.focus({preventScroll:true});});};}
   retry.type='button';retry.onclick=()=>catalogue.retry();arrows.append(previous,next,retry);
   catalogueNodes={category,name,detail,arrows,previous,next,retry};
  }
  const n=catalogueNodes,v=catalogue.view(),t=v.target;
  if(n.category.parentElement!==status)status.replaceChildren(n.category,n.name,n.detail,n.arrows);
  status.dataset.catalogueState=v.state;status.setAttribute('aria-label','Offline catalogue spotlight; not a telescope observation');
  n.category.textContent=v.state==='unavailable'?'CATALOGUE UNAVAILABLE'+(t?' · LAST VIEWED':''):'OFFLINE CATALOGUE';
  n.name.textContent=t?t.name:v.state==='unavailable'?'Offline catalogue unavailable':v.state==='empty'?'No catalogue objects':'Loading catalogue…';
  if(t){n.name.href='/planner?q='+encodeURIComponent(t.id);n.name.title='Explore '+t.id+' · reference images and source details where available';}
  else n.name.removeAttribute('href');
  n.detail.textContent=t?`${t.id} · RA ${t.ra_hours.toFixed(3)} h · Dec ${t.dec_degrees.toFixed(3)}° · not being observed`:v.state==='unavailable'?'Retry when the local catalogue is available.':'Local catalogue · no telescope action';
  n.detail.title=n.detail.textContent;n.previous.disabled=n.next.disabled=v.busy||v.total<2;n.retry.hidden=v.state!=='unavailable';
  catalogue.ensure();
 }
 function paintStatus(theme){
  if(production&&theme==='deep-space'){paintCatalogue();return;}
  status.removeAttribute('data-catalogue-state');status.removeAttribute('aria-label');status.replaceChildren();const category=el('span','identity-status-label'),text=el('strong','identity-status-value'),context=el('span','identity-status-context');
  if(production&&theme!=='deep-space'&&theme!=='holodeck'){category.textContent='OBSERVATORY';text.textContent=window.OpenSeestarWorkbenchStatus?.title||(page?'Device status below':'Device state loading');context.textContent=window.OpenSeestarWorkbenchStatus?.detail||'No command issued';status.append(category,text,context);if(['mission-control','starship'].includes(theme)){const readings=el('div','identity-readouts');for(const r of window.OpenSeestarWorkbenchStatus?.readings||[]){const field=el('span','identity-reading');field.append(el('small','',r.label),el('span','',r.value));readings.append(field);}status.append(readings);}return;}
  if(theme==='deep-space'){
   const t=SPOTLIGHTS[hour];category.textContent='OFFLINE CATALOGUE';text.textContent=t.name;context.textContent=`${t.id} · ${t.type.replaceAll('_',' ')} · not being observed`;
   const next=el('button','identity-next','›');next.type='button';next.setAttribute('aria-label','Next offline catalogue spotlight; no telescope action');next.onclick=()=>{hour=(hour+1)%SPOTLIGHTS.length;paintStatus(theme);status.querySelector('button').focus();};status.append(category,text,context,next);
  }else if(theme==='holodeck'){
   const t=SPOTLIGHTS[hour];category.textContent='CATALOGUE PROJECTION';text.textContent=t.name;context.textContent=`RA ${t.ra_hours.toFixed(3)} h · Dec ${t.dec_degrees.toFixed(3)}° · not a live sky view`;
   const grid=shape('svg',{viewBox:'0 0 110 48',class:'header-projection','aria-hidden':'true',focusable:'false'});
   grid.append(shape('ellipse',{cx:55,cy:24,rx:49,ry:19}),shape('ellipse',{cx:55,cy:24,rx:22,ry:19}),shape('path',{d:'M6 24h98M55 5v38M13 14Q55 32 97 14M13 34Q55 16 97 34'}));
   const coords=el('div','identity-coordinates');for(const [label,value]of [['Identity',t.id],['RA',t.ra_hours.toFixed(3)+' h'],['Dec',t.dec_degrees.toFixed(3)+'°']]){const field=el('span','identity-reading');field.append(el('small','',label),el('span','',value));coords.append(field);}status.append(category,text,context,grid,coords);
  }else{
   const bridge=theme==='starship',night=theme==='red-night-vision';category.textContent=bridge?'OBSERVATORY BRIDGE':night?'NIGHT WATCH':'DEVICE TELEMETRY';text.textContent=night?'Offline Lab · no control':bridge?'No telescope link':'Unavailable · Lab isolated';context.textContent=night?'Quiet instruments · no hardware connection':'No live source; battery, pointing and tracking unknown';status.append(category,text,context);
   if(!night){const readings=el('div','identity-readouts');readings.setAttribute('aria-label','Telescope readings unavailable in isolated Lab');for(const label of ['Battery','Tracking','Pointing']){const field=el('span','identity-reading');field.append(el('small','',label),el('span','','Unavailable'));readings.append(field);}status.append(readings);}
  }
 }
 function paint(theme){paintedTheme=theme;themePicker.value=theme;const supported=concept==='current'&&Object.hasOwn(backgrounds,theme);treatment.hidden=backgroundNote.hidden=!supported;appearance.hidden=!supported;const mode=supported?backgrounds[theme]:'minimal';background.value=mode;document.documentElement.dataset.identityBackground=mode;applyOpacity();
 if(supported&&mode==='illustrated'){const src='/artwork/'+theme+'-cinematic.webp';if(art.getAttribute('src')!==src)art.src=src;}else art.removeAttribute('src');
 document.documentElement.dataset.identityConcept=concept;note.textContent=CONCEPTS[concept].note;for(const glyph of document.querySelectorAll('.instrument-glyph'))if(glyph.dataset.dialect!==theme)glyph.replaceWith(instrumentIcon(glyph.dataset.instrument,theme));for(const b of picker.children)b.setAttribute('aria-pressed',String(b.dataset.conceptChoice===concept));paintStatus(theme);paintStates();}
 new MutationObserver(()=>{const theme=document.documentElement.dataset.theme;if(theme!==paintedTheme)paint(theme);}).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
 window.addEventListener('storage',e=>{if(![backgroundKey,opacityKey,widgetKey].includes(e.key))return;try{const value=JSON.parse(e.newValue)||{};if(e.key===backgroundKey){for(const t of Object.keys(backgrounds))backgrounds[t]=['minimal','illustrated'].includes(value[t])?value[t]:'minimal';}else{const target=e.key===opacityKey?opacities:widgetOpacities;for(const t of Object.keys(target))delete target[t];for(const t of Object.keys(backgrounds)){if(e.key===opacityKey&&validOpacity(value[t]))target[t]=value[t];else if(e.key===widgetKey)for(const [id,v]of Object.entries(value[t]||{}))if(toolFor(id)&&validOpacity(v))(target[t]??={})[id]=v;}}paint(document.documentElement.dataset.theme);}catch{}});
 return {paint,syncFocus:paintStates,icon:instrumentIcon};
}

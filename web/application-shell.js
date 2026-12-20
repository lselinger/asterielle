// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {DESTINATIONS,installSourceContext,installTransientMenus,pinDetails} from '/observatory-preferences.js';
import {installPageEnvironment} from '/workbench/page-environment.js';
/* Shared presentation only: native routes, existing status nodes, no device requests. */
import {instrumentIcon} from '/instrument.js';
import {installObservatoryHUD} from '/observatory-hud.js';
const root=document.documentElement,body=document.body;
const KEY='openseestar.shell.v1';
const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e;};
export async function prepareTheme(theme){
  // Reuse the validated artwork service; failure retains the material fallback.
  try{
    const data=await (prepareTheme.metadata??=fetch('/api/themes/artwork/v1',{signal:AbortSignal.timeout(5000)}).then(r=>{if(!r.ok)throw Error();return r.json();}));
    const url=data.themes?.[theme]?.slots?.main?.selected;
    if(typeof url==='string'&&/^\/visual\/[a-z0-9/_-]+\.(webp|png|jpe?g)$/.test(url)&&!url.includes('..')){const image=new Image();image.src=url;let timer;try{await Promise.race([image.decode(),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Artwork loading timed out')),5000);})]);}finally{clearTimeout(timer);}}
  }catch{/* Presentation never blocks settings or establishes device authority. */}
}
if(body.classList.contains('app-shell'))install();
function install(){
 let state={schema_version:1,sidebar:'auto',chrome:'atmosphere',artwork:true},readOnly=false;
 try{const saved=JSON.parse(localStorage.getItem(KEY));if(saved){if(saved.schema_version!==1||!['auto','compact','expanded'].includes(saved.sidebar)||!['atmosphere','quiet'].includes(saved.chrome)||typeof saved.artwork!=='boolean')throw Error();state=saved;}}catch{readOnly=true;}
 const page=location.pathname==='/planner'?'planner':location.pathname==='/imaging'?'imaging':location.pathname==='/settings'?'settings':'observatory';
 const labels={observatory:'Observatory',observe:'Observe',explore:'Explore Sky',plan:'Mission Control',wish:'WISH',magic:'MAGIC',framing:'Picture Perfect',projects:'Projects',capture:'Capture Planning',terrestrial:'Terrestrial',storage:'Storage',control:'Remote control',images:'Sessions & Images',equipment:'Equipment',setup:'Setup & Alignment',settings:'Settings',diagnostics:'Diagnostics'};
 function links(){
  const nav=node('nav');nav.setAttribute('aria-label','Main navigation');
  const tools=node('details','shell-tools'),summary=node('summary');summary.setAttribute('aria-label','Tools & settings');summary.append(instrumentIcon('settings',{tile:true}),node('span','nav-label','Tools & settings'));tools.append(summary);
  for(const [name,label,href,icon]of DESTINATIONS){
   const a=node('a','nav-item'),span=node('span','nav-label',label);a.href=href;
   a.dataset.shellView=name;a.dataset.guideId='nav.'+name;a.setAttribute('aria-label',label);a.title=label;a.append(instrumentIcon(icon,{tile:true}),span);
   if(['capture','setup','settings','diagnostics'].includes(name))tools.append(a);else nav.append(a);
  }nav.append(tools);return nav;
 }
 document.getElementById('main')?.setAttribute('tabindex','-1');
 const oldRail=document.querySelector('.rail'),rail=oldRail||node('aside','rail');rail.setAttribute('aria-label','Application');
 const oldNote=rail.querySelector('.rail-note'),brand=node('a','brand');brand.href='/';brand.setAttribute('aria-label','Asterielle home');const emblem=node('img','starlight-app-icon');emblem.src='/branding/favicon.png';emblem.alt='';emblem.width=32;emblem.height=32;brand.append(emblem);
 const words=node('span','brand-words','Asterielle');words.append(node('small','','Beyond Light & Sky'));brand.append(words);
 rail.replaceChildren(brand,links());if(oldNote)rail.append(oldNote);
 const toggle=node('button','shell-rail-toggle');toggle.id='shell-sidebar-toggle';toggle.type='button';toggle.append(node('span','shell-toggle-icon','⇤'),node('span','nav-label','Compact sidebar'));rail.append(toggle);
 if(!oldRail)body.prepend(rail);
 const previous=document.querySelector('.application-header,.imaging-header');
 const header=node('header','application-header shell-header');header.setAttribute('aria-label','Observatory identity and navigation');
 const menu=node('button','shell-menu');menu.id='shell-menu';menu.dataset.guideId='nav.menu';menu.type='button';menu.setAttribute('aria-label','Open application navigation');menu.setAttribute('aria-controls','shell-navigation');menu.setAttribute('aria-haspopup','dialog');menu.setAttribute('aria-expanded','false');menu.textContent='☰';
 const wordmark=node('a','shell-wordmark');wordmark.href='/';
 const mark=node('img','starlight-mark');mark.src='/branding/wordmark.webp';mark.alt='Asterielle · Beyond Light & Sky';mark.width=780;mark.height=208;wordmark.append(mark);
 const title=node('strong','shell-page');title.id='shell-page';
 const context=node('details','shell-context'),summary=node('summary','','Observatory tools');summary.setAttribute('aria-label','Observatory tools, guides and appearance');const tray=node('div','shell-context-content');
 let identity=previous?.querySelector('.application-identity');
 if(!identity){
  identity=node('div','application-identity');
  const detail=node('details','identity-details'),s=node('summary'),strong=node('strong','','Asterielle');strong.id='observatory-name-display';s.append(strong);detail.append(s);
  const expanded=node('div','identity-expanded');for(const id of ['identity-full-name','identity-default-site','identity-site-count']){const p=node('p');p.id=id;expanded.append(p);}detail.append(expanded);identity.append(detail);
  for(const id of ['active-site-display','configuration-state']){const p=node('p','small muted');p.id=id;identity.append(p);}
 }
 const notice=identity.querySelector('#configuration-state');notice?.setAttribute('role','status');
 if(notice){notice.classList.add('shell-notice');notice.remove();}
 tray.append(identity);installSourceContext(tray);context.dataset.transientMenu='';installTransientMenus();
 const topbar=document.querySelector('.topbar');
 const source=topbar?.querySelector('#source-chip');if(source){source.classList.add('shell-source');header.append(source);}
 if(topbar){topbar.classList.add('shell-source-details');tray.append(topbar);}
 const setup=node('a','','Telescope setup');setup.href='/telescope-setup';tray.append(setup);
 const appearance=node('details','shell-appearance'),appearanceTitle=node('summary','','Appearance options');appearance.append(appearanceTitle);
 const chromeLabel=node('label','','Header and sidebar'),chrome=node('select');chrome.id='shell-chrome';chrome.append(new Option('Shared atmosphere','atmosphere'),new Option('Quiet instruments','quiet'));chromeLabel.append(chrome);
 const artLabel=node('label','check-label'),art=node('input');art.type='checkbox';art.id='shell-artwork';artLabel.append(art,document.createTextNode(' Hide decorative panorama'));
 const preferenceStatus=node('p','small muted');preferenceStatus.setAttribute('role','status');
 if(readOnly)preferenceStatus.textContent='Navigation preferences unavailable; existing data preserved.';
 const appearanceBody=node('div','shell-appearance-body');
 appearanceBody.append(chromeLabel,artLabel,preferenceStatus);
 appearance.append(appearanceBody);
 pinDetails(appearance,appearanceBody);
 const utilities=node('div','shell-utilities');
 tray.append(appearance,utilities);context.append(summary,tray);
 const theme=previous?.querySelector('.theme-control')||document.querySelector('.theme-control');
 const identityNav=previous?.querySelector('.application-nav');identityNav?.remove();
 header.prepend(menu,wordmark,title);
 const {openMode}=installObservatoryHUD(header);
 const modeLink=node('button','','Observatory Mode');modeLink.type='button';
 modeLink.onclick=event=>{context.open=false;openMode(event); };tray.prepend(modeLink);
 if(theme)header.append(theme);header.append(context);
 const host=document.querySelector('.workspace,.imaging-shell')||body;
 host.prepend(header);if(notice)header.after(notice);previous?.remove();
 // One fixed decorative environment per document. Native routes remain native.
 const environment=node('div','app-environment');environment.setAttribute('aria-hidden','true');environment.append(node('div','app-panorama'),node('div','app-environment-shade'));body.prepend(environment);
 const dialog=node('dialog','shell-navigation');dialog.id='shell-navigation';dialog.setAttribute('aria-label','Application navigation');
 const drawerHead=node('div','shell-drawer-heading'),close=node('button','','×');close.type='button';close.setAttribute('aria-label','Close navigation');drawerHead.append(node('strong','','Asterielle'),close);dialog.append(drawerHead,links());body.append(dialog);
 function active(){
  const current=taskView();
  title.textContent=labels[current];
  for(const tools of document.querySelectorAll('.shell-tools'))if(['equipment','setup','settings','diagnostics'].includes(current))tools.open=true;
  for(const a of document.querySelectorAll('[data-shell-view]')){
   if(['framing','projects'].includes(a.dataset.shellView)){
    const url=new URL(a.href);
    if(['explore','plan','images'].includes(current))url.searchParams.set('from',current);
    else url.searchParams.delete('from');
    a.href=url;
   }
   const selected=a.dataset.shellView===current;a.classList.toggle('selected',selected);if(selected)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');}
 }
 function paint(){
  root.dataset.shellSidebar=state.sidebar;root.dataset.shellChrome=state.chrome;root.dataset.shellArtwork=state.artwork?'on':'off';chrome.value=state.chrome;art.checked=!state.artwork;
  const expanded=innerWidth>1100?state.sidebar!=='compact':state.sidebar==='expanded';toggle.setAttribute('aria-expanded',String(expanded));toggle.setAttribute('aria-label',expanded?'Collapse sidebar':'Expand sidebar');toggle.firstChild.textContent=expanded?'⇤':'⇥';
 }
 function save(){if(readOnly)return;try{localStorage.setItem(KEY,JSON.stringify(state));}catch{readOnly=true;preferenceStatus.textContent='Appearance applied here; browser storage is unavailable.';}}
 toggle.onclick=()=>{const expanded=innerWidth>1100?state.sidebar!=='compact':state.sidebar==='expanded';state.sidebar=expanded?'compact':'expanded';paint();save();};
 chrome.onchange=()=>{state.chrome=chrome.value;paint();save();};art.onchange=()=>{state.artwork=!art.checked;paint();save();};
 menu.onclick=()=>{context.open=false;dialog.showModal();menu.setAttribute('aria-expanded','true');};close.onclick=()=>dialog.close();
 dialog.onclose=()=>{menu.setAttribute('aria-expanded','false');if(innerWidth<=700)menu.focus();};
 function navigateClick(event){const a=event.target.closest('a');if(!a)return;dialog.close();if(a.pathname===location.pathname){setTimeout(()=>{scrollTo(0,0);const h=document.querySelector('#main h1');if(h){h.tabIndex=-1;h.focus({preventScroll:true});}},0);}}
 rail.addEventListener('click',navigateClick);dialog.addEventListener('click',navigateClick);
 dialog.addEventListener('click',event=>{if(event.target===dialog){const box=dialog.getBoundingClientRect();if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)dialog.close();}});
 window.addEventListener('resize',()=>{paint();if(innerWidth>700&&dialog.open)dialog.close();});window.addEventListener('hashchange',active);
 document.addEventListener('openseestar:theme',()=>{chrome.value=state.chrome;});
 const watermark=document.querySelector('.preview-stage>.watermark');if(watermark)watermark.parentElement.after(watermark);
 paint();active();body.dataset.shellReady='true';
 import('/mobile-login.js').then(m=>m.installPhoneLogin({host:utilities})).catch(()=>{});
 import('/guided-workflows.js').then(m=>m.installGuides({host:utilities})).catch(()=>{/* Existing UI remains usable before coordinated asset activation. */});
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',installPageEnvironment,{once:true});else queueMicrotask(installPageEnvironment);
}

export function taskView(){
 const hash=location.hash.slice(1),path=location.pathname;
 if(path==='/observe')return 'observe';
 if(path==='/magic')return 'magic';
 if(path==='/planner')return ['plan','plan-title','site-title','transfer-title','visibility-title'].includes(hash)?'plan':'explore';
 if(path==='/imaging')return ['images','sessions-title','imaging-preview-title','imaging-saved'].includes(hash)?'images':hash==='control'?'control':'capture';
 if(path==='/settings')return 'settings';
 if(path==='/telescope-setup')return 'setup';
 return ['equipment','setup','diagnostics'].includes(hash)?hash:'observatory';
}

// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {anchorView, basis, detectorHalfSize, lift, mirroredView, photoFramingAngle, positionAngle, project, radians, readFrame, sky, transport, viewingFrame, wrap} from '/framing-geometry.js';
import {createSkyCanvas} from '/framing-canvas.js';
import {framingSaveMessage} from '/framing-state.js';
import {createObjectLayers} from '/framing-objects.js';
import {defaultRegion,dimensions,mosaicLayer,requestRegion,resizeRegion,sameGeometry} from '/framing-mosaic.js';
import {appendTarget,newPlanItem,formatDuration, createStore, validateLibraryManifest, withPlanWrite} from '/planner-model.js';

import {getProject,openProjects,projectWrite,coverageSources} from '/photographic-projects.js';
import {installTransientMenus,returnDestination} from '/observatory-preferences.js';

const $=id=>document.getElementById(id);
const svg=$('sky'), canvas=$('stars'), context=canvas.getContext('2d');
const params=new URLSearchParams(location.search);
const detached=params.get('detached')==='1';
const route='/api/framing/v1';
const photography=createSkyCanvas(api,fitPhotograph,photoChanged);
const updateObjects=createObjectLayers(api,route,()=>showInspector($('objects-detail').querySelector('summary')));
const mosaic=mosaicLayer(api,route,render,applyEdit);
let chart,fitScale;
let coverage,coverageChart,activeProject,assessment;
let model, saved, draft, baseline, view, width, height, optics;
let zoom=1, tool='field', pending=false, drag=null, pinch=null, past=[];
let starCache=[], starRequest, starTimer;
const pointers=new Map();
const compact=matchMedia('(max-width:800px), (max-height:499px)');
const inspector=$('framing-inspector'), sheet=$('inspector-sheet'), dock=$('inspector-dock');
const actions=$('framing-actions'), actionDock=$('framing-action-dock');
const revisionSignal='asterielle.framing.revision';
const orientationKey='asterielle.framing.canvas-orientation.v1';
const orientations=['north','photo','composition'];
let orientation='north', activePhoto, photoReference;
const orientSelect=$('canvas-orientation');
let inspectorCollapsed=false, sheetReturn, latestRequest;
document.body.classList.toggle('framing-detached',detached);
$('pop-workspace').hidden=detached;

function arrangeInspector(){
  const shown=compact.matches?sheet.open:!inspectorCollapsed;
  const host=compact.matches?sheet:dock;
  if(inspector.parentElement!==host)host.append(inspector);
  const actionHost=shown?inspector:actionDock;
  if(actions.parentElement!==actionHost)actionHost.append(actions);
  dock.hidden=compact.matches||!shown;
  actionDock.hidden=shown;
  $('show-inspector').hidden=shown;
  $('show-inspector').setAttribute('aria-expanded',String(shown));
  $('show-inspector').setAttribute('aria-controls',compact.matches?'inspector-sheet':'framing-inspector');
  $('hide-inspector').textContent=compact.matches?'Done':'Hide';
  document.body.classList.toggle('framing-closed',!shown);
}

function showInspector(focus=$('hide-inspector'),trigger=document.activeElement){
  if(compact.matches&&!sheet.open){
    sheetReturn=trigger;
    sheet.showModal();
  }
  inspectorCollapsed=false;
  arrangeInspector();
  focus.focus();
}
$('show-inspector').onclick=event=>showInspector($('hide-inspector'),event.currentTarget);
$('hide-inspector').onclick=()=>{
  if(sheet.open){sheet.close();return;}
  inspectorCollapsed=true;
  arrangeInspector();
  $('show-inspector').focus();
};
sheet.addEventListener('close',()=>{
  arrangeInspector();
  if(compact.matches){
    (sheetReturn?.isConnected&&sheetReturn.getClientRects().length?sheetReturn:$('show-inspector')).focus();
  }
});
compact.addEventListener('change',()=>{
  const hadFocus=inspector.contains(document.activeElement);
  if(!compact.matches&&sheet.open)sheet.close();
  arrangeInspector();
  if(hadFocus)(dock.hidden?$('show-inspector'):$('hide-inspector')).focus();
});

const expand=$('expand-workspace');
expand.hidden=!document.fullscreenEnabled;
document.addEventListener('fullscreenchange',()=>{
  const active=!!document.fullscreenElement;
  expand.textContent=active?'Exit fullscreen':'Expand';
  expand.setAttribute('aria-pressed',String(active));
});
expand.onclick=async()=>{
  try{
    if(document.fullscreenElement)await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  }catch{notice('Fullscreen is unavailable in this window.',true);}
};

const zoomLimits=[.7, 6];
const initialName=()=>model.reference.name+' field';
const same=sameGeometry;
const regionHalf=()=>draft.mosaic?dimensions(draft.mosaic):detectorHalfSize(optics);
const dirty=()=>!!draft && (!same(draft,baseline)||$('composition-name').value!==(saved?.name??initialName()));
const frame=()=>basis(draft.ra_hours,draft.dec_degrees,draft.pa_deg);
function fittedScale(){
  // Measure only the sky. Viewport changes after fitting retain this angular scale.
  const diagonal=Math.hypot(...regionHalf());
  const shortest=Math.min(width,height);
  return Math.min(shortest*.73, Math.max(shortest-88,shortest*.5))/(2*diagonal);
}
const factor=()=>fitScale*zoom;

const point=(ray)=>{
  const plane=project(view,ray);
  return plane&&[width/2+plane[0]*factor(),height/2-plane[1]*factor()];
};

function notice(text,error=false){
  $('notice').textContent=text;
  $('notice').toggleAttribute('data-error',error);
  $('sheet-notice').textContent=text;
  $('sheet-notice').toggleAttribute('data-error',error);
}
async function api(url, options={}){
  const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(9000),...options});
  if(!response.ok){
    const value=await response.json().catch(()=>null);
    const error=new Error(response.status===401?'Sign in again to open your saved fields.':
      value?.error||'The framing service is unavailable.');
    error.status=response.status;
    throw error;
  }
  return await response.json();
}
function setLine(id,a,b){
  $(id).setAttribute('x1',a[0]); $(id).setAttribute('y1',a[1]);
  $(id).setAttribute('x2',b[0]); $(id).setAttribute('y2',b[1]);
}
function svgCircle(id,p){
  $(id).setAttribute('cx',p[0]); $(id).setAttribute('cy',p[1]);
}
function updateControls(){
  const state=saved?(dirty()?'Unsaved changes · R'+saved.revision:'Saved · R'+saved.revision):'Unsaved composition';
  if($('draft-state').textContent!==state)$('draft-state').textContent=state;
  if($('sheet-save-state').textContent!==state)$('sheet-save-state').textContent=state;
  const title=$('composition-name').value.trim()||model.reference.name;
  if($('composition-title').textContent!==title)$('composition-title').textContent=title;
  const latest=saved&&model.compositions.find(item=>item.composition_id===saved.composition_id);
  $('revision-update').hidden=!latest||latest.revision<=saved.revision;
  $('pop-workspace').disabled=detached||pending;
  $('centre-readout').textContent=draft.ra_hours.toFixed(6)+' h · '+draft.dec_degrees.toFixed(6)+'°';
  if(document.activeElement!==$('angle')) $('angle').value=draft.pa_deg;
  const form=$('precise-centre');
  for(const key of ['ra_hours','dec_degrees']){
    if(document.activeElement!==form.elements[key]) form.elements[key].value=draft[key];
  }
  $('undo').disabled=!past.length;
  $('save').textContent=saved?'Save new revision':'Save composition';
  $('save').disabled=pending||(!!saved&&!dirty())||(!!draft.mosaic&&!mosaic.ready());
  $('duplicate').hidden=!saved;
  $('duplicate').disabled=pending||(!!draft.mosaic&&!mosaic.ready());
  $('add-plan').disabled=!saved||dirty()||pending;
  $('add-plan').textContent=draft.mosaic?'Plan this mosaic':'Add to Mission Control';
  $('plan-availability').textContent=pending?'Wait for the save to finish.':
    !saved||dirty()?'Save the composition to plan its visits.':'';
  $('match-photo-framing').disabled=pending;
  $('zoom-value').textContent=Number(zoom.toFixed(1))+'×';
}
function readPhotoPose(value){
  return value&&Object.hasOwn(value,'name')&&typeof value.name==='string'&&value.name.length<=255&&
    ['FITS WCS','Local catalogue solve'].includes(value.kind)&&
    Number.isFinite(value.ra_hours)&&value.ra_hours>=0&&value.ra_hours<24&&
    Number.isFinite(value.dec_degrees)&&Math.abs(value.dec_degrees)<90-1e-9&&
    Number.isFinite(value.pa_deg)&&value.pa_deg>=0&&value.pa_deg<360&&
    [-1,1].includes(value.parity)&&
    [value.column_arcsec,value.row_arcsec].every(v=>Number.isFinite(v)&&v>0)?value:null;
}
function orientationState(){
  return {orientation,photo:photoReference};
}
function writeOrientation(){
  try{localStorage.setItem(orientationKey,JSON.stringify(orientationState()));}
  catch{/* Viewing orientation is still available without browser storage. */}
}
function showOrientation(){
  orientSelect.options[1].disabled=!photoReference;
  orientSelect.value=orientation;
  const button=$('match-photo-framing');
  button.hidden=!draft||photoFramingAngle(activePhoto,regionHalf())===null;
  button.disabled=pending;
  button.title=activePhoto?'Match the centre and long axis of '+activePhoto.name:'';
  const detail=$('photo-pose');
  detail.hidden=!photoReference;
  if(!photoReference)return;
  const photo=activePhoto??photoReference;
  const parity=photo.parity===-1?'reflected raster':'standard raster';
  detail.textContent=photo.name+' · '+photo.kind+' · Raster top '+photo.pa_deg.toFixed(2)+
    '° east of north · '+photo.column_arcsec.toFixed(3)+' × '+photo.row_arcsec.toFixed(3)+
    ' arcsec/px · '+parity+'. Match photo framing aligns the long axes and keeps the optical dimensions.';
}
function adoptOrientation(state){
  photoReference=readPhotoPose(state?.photo);
  orientation=orientations.includes(state?.orientation)?state.orientation:'north';
  if(orientation==='photo'&&!photoReference)orientation='north';
  showOrientation();
}
function photoChanged(pose){
  activePhoto=readPhotoPose(pose);
  if(activePhoto){
    photoReference=activePhoto;
    writeOrientation();
  }
  showOrientation();
  if(orientation==='photo'&&activePhoto)render();
}
const orientationAnchor=()=>orientation==='photo'?photoReference:orientation==='composition'?draft:null;
function orientView(){
  const next=viewingFrame(view[0],orientationAnchor());
  if(next.some((axis,i)=>axis.some((value,k)=>Math.abs(value-view[i][k])>1e-12)))view=next;
}

function renderCoverage(){
  const layer=$('coverage-layer'),legend=$('coverage-legend');
  const valid=!!coverage&&coverage.data.root===saved?.field_id&&!dirty();
  const enabled=$('show-coverage').checked;
  const visible=valid&&enabled;
  $('coverage-options').hidden=!visible;
  if(coverage){
    $('coverage-feedback').hidden=valid||!enabled;
    $('coverage-feedback').textContent='This assessment belongs to saved '+(activeProject?'R'+activeProject.number:'framing')+'. Return to that revision to see coverage.';
    $('coverage-return').hidden=valid||!enabled;
  }
  layer.toggleAttribute('hidden',!visible);
  legend.hidden=!visible;
  if(!visible||coverageChart===chart)return;
  coverageChart=chart;
  const {frame,bounds,grid}=coverage.data;
  const [left,bottom,right,top]=bounds;
  const x=i=>left+i*(right-left)/grid,y=i=>bottom+i*(top-bottom)/grid;
  for(const [kind,runs] of Object.entries(coverage.runs)){
    const path=[];
    for(const [j,start,end] of runs){
      const corners=[[x(start),y(j)],[x(end),y(j)],[x(end),y(j+1)],[x(start),y(j+1)]]
        .map(([u,v])=>point(lift(frame,u,v)));
      if(corners.every(Boolean))path.push('M'+corners.map(p=>p.map(v=>v.toFixed(2)).join(',')).join('L')+'Z');
    }
    layer.querySelector('.coverage-'+kind).setAttribute('d',path.join(''));
  }
}

$('show-coverage').onchange=renderCoverage;

orientSelect.onchange=()=>{
  orientation=orientSelect.value;
  writeOrientation();
  render();
};
$('match-photo-framing').onclick=()=>{
  if(!activePhoto||pending)return;
  const pa_deg=photoFramingAngle(activePhoto,regionHalf());
  if(pa_deg===null)return;
  const {ra_hours,dec_degrees}=activePhoto;
  view=basis(ra_hours,dec_degrees);
  applyEdit({...draft,ra_hours,dec_degrees,pa_deg});
  refreshStars();
  $('photo-match-status').textContent='Applied the centre and matched angle of '+activePhoto.name+' to the draft.';
};

function render(){
  if(!width||!height)return;
  // Hold the projection fixed for the inverse transform of an active edit.
  // Following a rotating composition mid-gesture would move its own handle.
  if(!drag&&!pinch)orientView();
  const scale=factor();
  if(!chart||chart.view!==view||chart.width!==width||chart.height!==height||chart.factor!==scale){
    chart={view,width,height,factor:scale,ray:view[0],point,reference:model.catalogue_reference.id,
      radius:Math.atan(Math.hypot(width,height)/2/scale)/radians};
    photography.changeView(chart);
  }
  renderCoverage();
  const marks=$('show-objects').checked;
  const ratio=Math.min(window.devicePixelRatio||1,2);
  if(canvas.width!==Math.round(width*ratio)||canvas.height!==Math.round(height*ratio)){
    canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
  }
  context.setTransform(ratio,0,0,ratio,0,0);
  context.clearRect(0,0,width,height);
  context.fillStyle=getComputedStyle(svg).getPropertyValue('--framing-star');
  context.beginPath();
  for(const ray of $('show-stars').checked?starCache:[]){
    const coords=point(ray);
    if(!coords)continue;
    const [x,y]=coords;
    if(x>=0&&x<=width&&y>=0&&y<=height){context.moveTo(x+1.25,y);context.arc(x,y,1.25,0,Math.PI*2);}
  }
  context.fill();
  const oriented=frame(), [halfX,halfY]=regionHalf();
  const chartAngle=readFrame(view)?.pa_deg;
  const reflected=mirroredView(view);
  $('framing-axes').textContent=chartAngle===undefined?'Pole · north undefined':
    (Math.min(chartAngle,360-chartAngle)<.05?(reflected?'N ↑   E →':'N ↑   E ←'):
      'Map top '+chartAngle.toFixed(1)+'° east of north'+(reflected?' · mirrored':''));
  const corners=[[-halfX,-halfY],[halfX,-halfY],[halfX,halfY],[-halfX,halfY]].map(([x,y])=>point(lift(oriented,x,y)));
  const centre=point(oriented[0]), top=point(lift(oriented,0,halfY));
  const footprintVisible=corners.every(Boolean)&&centre&&top;
  for(const id of ['footprint','rotation-stem','rotation-handle','rotation-hit','field-cross']){
    $(id).toggleAttribute('hidden',!footprintVisible);
  }
  if(footprintVisible){
    $('footprint').setAttribute('points',corners.map(p=>p.join(',')).join(' '));
    const [x,y]=centre;
    $('field-cross').setAttribute('d',`M ${x-8} ${y} h 16 M ${x} ${y-8} v 16`);
    const distance=Math.hypot(top[0]-x,top[1]-y);
    const handle=top.map((a,i)=>a+22*(a-centre[i])/Math.max(distance,1e-6));
    setLine('rotation-stem',top,handle);
    svgCircle('rotation-handle',handle);svgCircle('rotation-hit',handle);
  }
  const reference=model.catalogue_centre;
  const pin=point(basis(reference.ra_hours,reference.dec_degrees)[0]);
  $('catalogue-pin').toggleAttribute('hidden',!pin||!marks);
  if(pin)svgCircle('catalogue-pin',pin);
  const dimensions=model.catalogue_reference.dimensions;
  const outline=dimensions?.definition==='source major/minor axis'&&
    ['major_arcmin','minor_arcmin','position_angle_degrees'].every(k=>Number.isFinite(dimensions[k]))&&
    dimensions.major_arcmin>0&&dimensions.minor_arcmin>0&&dimensions.major_arcmin<=600&&dimensions.minor_arcmin<=600;
  $('outline-legend').hidden=!outline||!marks;
  $('outline').toggleAttribute('hidden',!outline||!marks);
  if(outline){
    const shape=basis(reference.ra_hours,reference.dec_degrees,dimensions.position_angle_degrees);
    const points=Array.from({length:64},(_,index)=>{
      const t=index*Math.PI/32;
      return point(lift(shape,Math.tan(dimensions.minor_arcmin*radians/120)*Math.cos(t),
        Math.tan(dimensions.major_arcmin*radians/120)*Math.sin(t)));
    });
    $('outline').setAttribute('d',points.every(Boolean)?'M '+points.map(p=>p.join(',')).join(' L ')+' Z':'');
  }
  const y=height-17;
  const span=factor()*2*Math.tan(.5*radians);
  $('angular-scale').setAttribute('d',`M 12 ${y-4} v 8 M 12 ${y} h ${span} v 4 m 0 -8 v 4`);
  $('scale-label').setAttribute('x',12);
  $('scale-label').setAttribute('y',y-8);
  mosaic.render(draft,saved,chart,scale,oriented,detectorHalfSize(optics),point,
    !!drag&&drag.gesture!=='pan');
  updateControls();
  updateObjects({...chart,draft},oriented,[halfX,halfY]);
}

function syncAppearance(){
  const theme=document.documentElement.dataset.theme;
  const defaults={'deep-space':88,'mission-control':94,'red-night-vision':97,starship:90,holodeck:80};
  let value=defaults[theme]??90;
  try{
    const saved=JSON.parse(localStorage.getItem('openseestar.workbench.identity.v1.panel-opacity'))?.[theme];
    if(Number.isInteger(saved)&&saved>=25&&saved<=100)value=saved;
  }catch{/* Preserve the theme default when storage is unavailable. */}
  document.body.style.setProperty('--framing-opacity',value+'%');
  render();
}
function refreshStars(){
  clearTimeout(starTimer);
  starRequest?.abort();
  const request=new AbortController();
  starRequest=request;
  if(!starCache.length)$('star-state').textContent='Loading offline catalogue…';
  starTimer=setTimeout(async()=>{
    const where=sky(view[0]);
    const radius=Math.min(74,Math.max(1,chart.radius+.5));
    try{
      const data=await api(route+'/stars?'+new URLSearchParams({...where,radius}),
        {signal:AbortSignal.any([request.signal,AbortSignal.timeout(9000)])});
      if(request.signal.aborted)return;
      starCache=data.stars.map(([ra,dec])=>basis(ra/15,dec)[0]);
      $('star-state').textContent=data.limited?'Catalogue positions · HYG · zoom for more stars':'Catalogue positions · HYG';
      render();
    }catch{
      if(!request.signal.aborted) $('star-state').textContent='Sky catalogue refresh unavailable';
    }
  },140);
}
function fitPhotograph(scene){
  view=scene.view;
  orientView();
  const corners=[scene.left,scene.left+scene.width/scene.factor].flatMap(x=>
    [scene.top,scene.top-scene.height/scene.factor].map(y=>project(view,lift(scene.view,x,y))));
  const halfX=Math.max(...corners.map(p=>Math.abs(p[0])));
  const halfY=Math.max(...corners.map(p=>Math.abs(p[1])));
  fitScale=.87*Math.min(width/(2*halfX),height/(2*halfY));
  zoom=1;
  render();refreshStars();
}
function viewField(){
  view=basis(draft.ra_hours,draft.dec_degrees);
  fitScale=fittedScale();
  zoom=1;render();refreshStars();
}
function remember(before){
  if(!same(before,draft)){
    past.push(before);
    if(past.length>30)past.shift();
  }
}
function applyEdit(next){
  const before=draft;
  draft=next;
  remember(before);
  render();
}
function setZoom(value, cursor){
  const next=Math.min(zoomLimits[1],Math.max(zoomLimits[0],value));
  if(next===zoom)return;
  if(cursor){
    const scale=fitScale*next;
    view=anchorView(view,rayAt(cursor),(cursor[0]-width/2)/scale,(height/2-cursor[1])/scale,
      orientationAnchor(),scale);
  }
  zoom=next;
  render();refreshStars();
}
function rayAt([x,y]){
  return lift(view,(x-width/2)/factor(),(height/2-y)/factor());
}
function pointerPosition(event){
  const p=new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse());
  return [p.x,p.y];
}
function pinchDistance(){
  const [a,b]=pointers.values();
  return Math.hypot(a[0]-b[0],a[1]-b[1]);
}
svg.addEventListener('pointerdown',event=>{
  if(!model||event.button!==0||pointers.size>=2)return;
  const panel=event.target.dataset.panel;
  if(panel&&tool==='field'){mosaic.choose(Number(panel));return;}
  const p=pointerPosition(event);
  svg.setPointerCapture(event.pointerId);
  svg.focus({preventScroll:true});
  pointers.set(event.pointerId,p);
  if(pointers.size===2){
    if(drag)remember(drag.before);
    drag=null;pinch={start:Math.max(1,pinchDistance()),zoom};
    return;
  }
  const origin=rayAt(p), rotation=event.target.id==='rotation-hit';
  const handle=event.target.dataset.resize, axes=frame();
  const gesture=tool==='pan'?'pan':rotation?'rotate':handle!==undefined?'resize':event.target.id==='footprint'?'move':null;
  if(!gesture)return;
  drag={gesture,id:event.pointerId,origin,before:draft,view,original:axes,axes,
    handle:Number(handle),grab:handle===undefined?null:project(axes,origin),
    bearing:positionAngle(basis(draft.ra_hours,draft.dec_degrees),origin)};
});
svg.addEventListener('pointermove',event=>{
  if(!pointers.has(event.pointerId))return;
  pointers.set(event.pointerId,pointerPosition(event));
  if(pinch&&pointers.size===2){setZoom(pinch.zoom*pinchDistance()/pinch.start);return;}
  if(drag?.id!==event.pointerId)return;
  const cursor=rayAt(pointers.get(event.pointerId));
  if(drag.gesture==='pan'){
    // Use a fixed chart for the inverse transform throughout the gesture.
    const [x,y]=pointers.get(event.pointerId);
    const fromStart=lift(drag.view,(x-width/2)/factor(),(height/2-y)/factor());
    const moved=transport(drag.view,fromStart,drag.origin);
    if(moved){view=moved;render();}
  }else if(drag.gesture==='resize'){
    const next=drag.grab&&resizeRegion(drag,cursor,mosaic.locked());
    if(next){draft=next;render();}
  }else if(drag.gesture==='rotate'){
    const at=positionAngle(basis(drag.before.ra_hours,drag.before.dec_degrees),cursor);
    if(at!==null&&drag.bearing!==null){
      draft={...drag.before,pa_deg:wrap(drag.before.pa_deg+at-drag.bearing)};
      render();
    }
  }else{
    const moved=transport(drag.original,drag.origin,cursor);
    const next=moved&&readFrame(moved);
    if(next){draft={...draft,...next};render();}
    else notice('Move slightly away from the pole to keep a defined orientation.',true);
  }
});
function endPointer(event){
  if(!pointers.delete(event.pointerId))return;
  pinch=null;
  if(drag?.id!==event.pointerId)return;
  if(drag.gesture==='pan'){
    refreshStars();
  }else remember(drag.before);
  drag=null;
  render();
}
for(const type of ['pointerup','pointercancel','lostpointercapture']) svg.addEventListener(type,endPointer);
svg.parentElement.addEventListener('wheel',event=>{
  if(!model||!width||!event.deltaY||event.ctrlKey||event.metaKey)return;
  event.preventDefault();
  if(pointers.size)return;
  const unit=event.deltaMode===1?16:event.deltaMode===2?height:1;
  const distance=Math.max(-400,Math.min(400,event.deltaY*unit));
  setZoom(zoom*Math.exp(-distance*.0015),pointerPosition(event));
},{passive:false});
svg.addEventListener('keydown',event=>{
  const shifts={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,1],ArrowDown:[0,-1]};
  const shift=shifts[event.key];
  if(event.key==='+'||event.key==='='){event.preventDefault();setZoom(zoom*1.25);}
  if(event.key==='-'){event.preventDefault();setZoom(zoom/1.25);}
  if(!shift)return;
  event.preventDefault();
  const step=(event.shiftKey ? .25 : .05)*radians;
  if(tool==='pan'){
    const pos=sky(lift(view,shift[0]*step,shift[1]*step));
    view=basis(pos.ra_hours,pos.dec_degrees);render();refreshStars();
    return;
  }
  const oriented=frame();
  const local=transport(view,view[0],oriented[0])||basis(draft.ra_hours,draft.dec_degrees);
  const moved=transport(oriented,local[0],lift(local,shift[0]*step,shift[1]*step));
  const next=moved&&readFrame(moved);
  if(next)applyEdit({...draft,...next});
});
for(const name of ['field','pan']){
  $(name+'-tool').onclick=()=>{
    tool=name;svg.dataset.tool=name;
    for(const choice of ['field','pan']) $(choice+'-tool').setAttribute('aria-pressed',String(choice===tool));
  };
}
$('zoom-out').onclick=()=>setZoom(zoom/1.25);
$('zoom-in').onclick=()=>setZoom(zoom*1.25);
$('fit').onclick=viewField;
$('undo').onclick=()=>{
  if(!past.length)return;
  const before=draft;
  draft=past.pop();
  if(!!before.mosaic!==!!draft.mosaic)viewField();
  else render();
};
$('framing-mode').onchange=event=>{
  applyEdit({...draft,mosaic:event.target.value==='mosaic'?defaultRegion():null});
  viewField();
};
$('mosaic-reset').onclick=()=>applyEdit({...draft,mosaic:{...defaultRegion(),overlap:draft.mosaic.overlap}});
$('reset-centre').onclick=()=>{
  if(Math.abs(model.catalogue_centre.dec_degrees)>=90-1e-9){
    notice('The catalogue centre is at a pole. Enter a nearby centre to define orientation.',true);
    return;
  }
  applyEdit({...draft,...model.catalogue_centre});viewField();
};
$('composition-name').addEventListener('input',updateControls);
$('angle').addEventListener('change',event=>{
  const field=event.currentTarget;
  if(field.value===''||!field.validity.valid){notice('Enter an angle from 0 up to 360 degrees.',true);field.value=draft.pa_deg;return;}
  applyEdit({...draft,pa_deg:Number(field.value)});
});
$('precise-centre').onsubmit=event=>{
  event.preventDefault();
  const fields=event.currentTarget.elements;
  const dec=fields.dec_degrees.valueAsNumber;
  if(Math.abs(dec)>=90-1e-9){notice('Choose a centre away from the exact pole.',true);return;}
  applyEdit({...draft,ra_hours:fields.ra_hours.valueAsNumber,dec_degrees:dec});viewField();
};
addEventListener('beforeunload',event=>{
  if(!leaving&&(dirty()||pending)){event.preventDefault();event.returnValue='';}
});

let leaving=false,continueNavigation,linkFocus;
const leave=$('leave-framing');
function navigate(url,historyKey){
  const complete=()=>historyKey?window.navigation.traverseTo(historyKey):location.assign(url);
  if(leaving||!dirty()&&!pending){complete();return;}
  if(leave.open)return;
  continueNavigation=complete;
  const focused=document.activeElement;
  const menu=focused?.closest('details[data-transient-menu]');
  linkFocus=menu?.querySelector('summary')??focused;
  $('leave-framing-error').textContent=pending?'A change is still being saved. Wait for it to finish.':'';
  $('leave-discard').disabled=pending;
  $('leave-save').disabled=pending;
  leave.showModal();
}
$('leave-stay').onclick=()=>leave.close();
leave.addEventListener('close',()=>linkFocus?.focus({preventScroll:true}));
leave.addEventListener('cancel',event=>{if(pending)event.preventDefault();});
$('leave-discard').onclick=()=>{leaving=true;continueNavigation();};
$('leave-save').onclick=async()=>{
  $('leave-save').disabled=$('leave-discard').disabled=$('leave-stay').disabled=true;
  if(await save(saved?'revise':'create')&&!dirty()){
    leaving=true;continueNavigation();return;
  }
  $('leave-framing-error').textContent=$('notice').textContent||'The draft still has unsaved changes. Check its values and try again.';
  $('leave-save').disabled=$('leave-discard').disabled=$('leave-stay').disabled=false;
};
document.addEventListener('click',event=>{
  const anchor=event.target.closest('a[href]');
  if(!anchor||event.defaultPrevented||event.button||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||
    anchor.target==='_blank'||anchor.hasAttribute('download'))return;
  const url=new URL(anchor.href);
  if(url.origin!==location.origin||url.pathname===location.pathname&&url.search===location.search&&url.hash) return;
  if(dirty()||pending){event.preventDefault();navigate(url.href);}
});
window.navigation?.addEventListener('navigate',event=>{
  const url=new URL(event.destination.url);
  if(leaving||!event.cancelable||event.navigationType!=='traverse'||url.origin!==location.origin||
     url.pathname===location.pathname&&url.search===location.search||!dirty()&&!pending)return;
  event.preventDefault();
  navigate(url.href,event.destination.key);
});
const returnLink=$('workspace-return');
const origin=returnDestination(params);
returnLink.textContent='← Return to '+origin.label;
returnLink.href=origin.href;
returnLink.hidden=false;
$('framing-workbench').hidden=origin.href==='/';
const workspaceMenu=document.querySelector('.framing-navigation');
const desktopNavigation=matchMedia('(min-width:1100px)');
function fitWorkspaceNavigation(){
  workspaceMenu.open=desktopNavigation.matches;
  workspaceMenu.toggleAttribute('data-transient-menu',!desktopNavigation.matches);
}
fitWorkspaceNavigation();
desktopNavigation.addEventListener('change',fitWorkspaceNavigation);
installTransientMenus();

function fieldQuery(values){
  const query=new URLSearchParams(values);
  for(const key of ['from','returnPlan','returnVisit','returnField','returnProject','project','projectVersion','detached','photoArchive']){
    if(params.has(key)&&!query.has(key))query.set(key,params.get(key));
  }
  return query;
}

async function refreshRevisions(){
  latestRequest?.abort();
  const request=latestRequest=new AbortController();
  try{
    const query=new URLSearchParams({target:model.reference.id});
    const result=await api(route+'?'+query,{signal:AbortSignal.any([request.signal,AbortSignal.timeout(9000)])});
    if(request.signal.aborted)return;
    model.compositions=result.compositions;
    showRecall();
    updateControls();
  }catch{/* An unavailable revision list never changes the current base revision. */}
}

function showRecall(){
  const select=$('recall');
  select.replaceChildren(new Option('Choose a saved composition',''),
    ...model.compositions.map(f=>new Option(f.name+' · R'+f.revision,f.field_id)));
  if(saved&&!model.compositions.some(f=>f.field_id===saved.field_id)){
    select.add(new Option(saved.name+' · pinned R'+saved.revision,saved.field_id));
  }
  select.value=saved?.field_id||'';
  $('recall').closest('label').hidden=!model.compositions.length;
}
$('recall').onchange=event=>{
  if(!event.target.value)return;
  navigate('/framing?'+fieldQuery({field:event.target.value,open:'framing'}));
  event.target.value=saved?.field_id||'';

};
async function save(action){
  if(pending||draft.mosaic&&!mosaic.ready())return;
  if(!$('angle').reportValidity())return;
  pending=true;updateControls();
  const sent={...draft}, name=$('composition-name').value;
  try{
    const settings=await api('/api/settings/v1');
    const data=await api(route,{method:'POST',headers:{'Content-Type':'application/json',
      'X-OpenSeestar-CSRF':settings.csrf_token},body:JSON.stringify({
      action,base_field:saved?.field_id??null,name,subject_id:model.reference.id,
      centre:{ra_hours:sent.ra_hours,dec_degrees:sent.dec_degrees},pa_deg:sent.pa_deg,...(sent.mosaic?{mosaic:sent.mosaic}:{})})});
    saved=data.field;optics=saved.optics;
    baseline={...saved.centre,pa_deg:saved.pa_deg,mosaic:requestRegion(saved.mosaic)};
    if($('composition-name').value===name)$('composition-name').value=saved.name;
    model.compositions=[saved,...model.compositions.filter(item=>item.composition_id!==saved.composition_id)];
    const query=fieldQuery({field:saved.field_id,open:'framing'});
    history.replaceState(null,'','/framing?'+query);
    latestRequest?.abort();
    showRecall();
    try{localStorage.setItem(revisionSignal,JSON.stringify({
      subject:model.reference.id,field:saved.field_id,
    }));}catch{/* Revision checks still run on the server. */}
    notice('');
    return true;
  }catch(error){
    notice(framingSaveMessage(error),true);
    if(error.status===409)refreshRevisions();
  }
  finally{pending=false;render();}
}
$('save').onclick=()=>save(saved?'revise':'create');
$('duplicate').onclick=()=>save('duplicate');

async function storeForPlans(){
  const catalogue=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));
  const store=createStore(localStorage,catalogue);
  if(!store.writable)throw Error(store.problem);
  return {catalogue,store,state:store.state};
}
function panelGoals(){
  if(!saved?.mosaic)return [];
  return Array.from($('plan-panel-rows').children).flatMap((row,i)=>row.querySelector('input[type="checkbox"]').checked?
    [{panel:saved.mosaic.panels[i],minutes:row.querySelector('input[type="number"]').valueAsNumber}]:[]);
}
function updatePanelGoals(){
  const goals=panelGoals(), valid=goals.length>0&&goals.every(({minutes})=>Number.isInteger(minutes)&&minutes>=1&&minutes<=720);
  $('plan-submit').disabled=!valid;
  const common=$('plan-common-minutes');
  $('plan-common-minutes').setCustomValidity(common.value&&!Number.isInteger(common.valueAsNumber)?'Enter whole minutes.':'');
  const total=goals.reduce((sum,row)=>sum+row.minutes,0);
  $('plan-panel-total').textContent=valid?goals.length+(goals.length===1?' panel · ':' panels · ')+formatDuration(total*60)+' total requested':
    'Select panels and enter a valid goal for each.';
}
function preparePanels(panels){
  $('plan-panels').hidden=!panels;
  $('plan-default').hidden=!!panels;
  $('plan-submit').textContent=panels?'Add selected panels':'Add unscheduled visit';
  $('plan-submit').disabled=false;
  $('plan-panel-rows').replaceChildren();
  if(!panels)return;
  $('plan-common-minutes').value=30;
  $('mosaic-visit-filter').value=$('mosaic-visit-seconds').value='';
  for(const panel of panels){
    const row=document.createElement('div'),label=document.createElement('label');
    const pick=document.createElement('input'),minutes=document.createElement('input');
    pick.type='checkbox';pick.checked=true;
    label.append(pick,' Panel '+panel.number);
    minutes.type='number';minutes.min=1;minutes.max=720;minutes.step=1;minutes.value=30;
    minutes.setAttribute('aria-label','Panel '+panel.number+' integration goal in minutes');
    minutes.disabled=!pick.checked;
    pick.onchange=()=>{minutes.disabled=!pick.checked;updatePanelGoals();};
    minutes.oninput=updatePanelGoals;
    row.append(label,minutes);
    $('plan-panel-rows').append(row);
  }
  updatePanelGoals();
}
$('plan-common-minutes').onchange=$('plan-common-minutes').oninput=event=>{
  for(const minutes of $('plan-panel-rows').querySelectorAll('input[type=number]'))minutes.value=event.target.value;
  updatePanelGoals();
};
for(const [id,checked] of [['plan-all-panels',true],['plan-no-panels',false]]){
  $(id).onclick=()=>{
    for(const pick of $('plan-panel-rows').querySelectorAll('input[type="checkbox"]')){
      pick.checked=checked;pick.onchange();
    }
  };
}

$('add-plan').onclick=async()=>{
  if(!saved||dirty()||pending)return;
  try{
    const {state}=await storeForPlans();
    const plans=$('plan-select');
    plans.replaceChildren(...state.plans.map(p=>new Option(p.name,p.id)));
    if(!state.plans.length)plans.add(new Option('My first night','new'));
    else plans.value=state.selected_plan_id??state.plans[0].id;
    $('plan-heading').textContent=saved.mosaic?'Add mosaic panels':'Add a visit';
    $('plan-field').textContent=saved.name+' · revision '+saved.revision;
    $('plan-feedback').textContent='';
    preparePanels(saved.mosaic?.panels);
    $('plan-dialog').showModal();
  }catch(error){notice(error.message,true);}
};
$('cancel-plan').onclick=()=>$('plan-dialog').close();
$('plan-form').onsubmit=async event=>{
  event.preventDefault();
  if(pending||!saved||dirty())return;
  const field=saved, selected=$('plan-select').value;
  if(saved.mosaic&&$('plan-submit').disabled)return;
  pending=true;
  const submit=event.currentTarget.querySelector('button[type="submit"]');submit.disabled=true;
  try{
    const selection=field.mosaic?panelGoals():null;
    const {plan,visit}=await withPlanWrite(async()=>{
      const {catalogue,store,state}=await storeForPlans();
      let plan=state.plans.find(p=>p.id===selected);
      if(!plan&&(selected!=='new'||state.plans.length))throw Error('The plan list changed. Reopen this dialog.');
      if(field.mosaic){
        if(!selection.length||selection.some(x=>!Number.isInteger(x.minutes)||x.minutes<1||x.minutes>720))
          throw Error('Choose at least one panel and enter whole-minute integration goals from 1 to 720.');
        if(!plan){
          appendTarget(state,{id:selection[0].panel.field_id},catalogue);
          plan=state.plans.find(p=>p.id===state.selected_plan_id);
          plan.items=[];
        }
        if(plan.items.length+selection.length>100)
          throw Error('Choose fewer panels. A plan can hold up to 100 visits.');
        const filter=$('mosaic-visit-filter').value||null;
        const seconds=Number($('mosaic-visit-seconds').value)||null;
        const visits=selection.map(({panel,minutes})=>{
          const item=newPlanItem(panel.field_id,minutes,catalogue);
          return filter||seconds?{...item,capture:{filter,seconds}}:item;
        });
        plan.items.push(...visits);
        state.selected_plan_id=plan.id;
        store.save(state);
        return {plan:plan.id,visit:visits[0].id};
      }
      const existing=plan?.items.find(item=>item.target_id===field.field_id);
      if(existing)return {plan:plan.id,visit:existing.id};
      state.selected_plan_id=plan?.id??null;
      appendTarget(state,{id:field.field_id},catalogue);
      plan=state.plans.find(p=>p.id===state.selected_plan_id);
      store.save(state);
      return {plan:plan.id,visit:plan.items.at(-1).id};
    });
    $('plan-dialog').close();
    pending=false;
    location.assign('/planner?'+new URLSearchParams({plan,visit,from:'framing',returnField:field.field_id,...(activeProject?{returnProject:activeProject.id}:{})})+'#plan');
  }catch(error){$('plan-feedback').textContent=error.message;}
  finally{pending=false;submit.disabled=false;}
};

// An explicit pop-out starts from a one-time copy. Its immutable base is
// fetched independently so the server can reject concurrent revision writes.
const layerIds=['show-objects','show-labels','show-stars'];
$('pop-workspace').onclick=()=>{
  if(detached||!model||pending||!chart)return;
  const query=fieldQuery({...(saved?{field:saved.field_id}:{target:model.reference.id}),open:'framing'});
  if($('show-coverage').checked&&assessment?.root===saved?.field_id){
    query.set('show','coverage');
    query.set('projectVersion',activeProject.viewed_version);
    query.set('coverageGeneration',assessment.generation);
    query.set('evidence',$('coverage-evidence').value);
    query.set('method',$('coverage-method').value);
  }
  query.set('detached','1');
  const token=crypto.randomUUID();
  const snapshot={
    field:saved?.field_id??null, subject:model.reference.id, draft, past, view, fitScale, zoom, tool,
    name:$('composition-name').value, panel:mosaic.selected(), survey:photography.preferences(), orientation:orientationState(),
    layers:layerIds.map(id=>$(id).checked), lock:mosaic.locked(),
  };
  const child=window.open('about:blank','_blank','popup,width=1200,height=800');
  if(!child){notice('Allow pop-ups for this observatory to open a separate workspace.',true);return;}
  try{
    child.sessionStorage.setItem('framing-handoff-'+token,JSON.stringify(snapshot));
    child.opener=null;
    child.location.replace('/framing?'+query+'#'+token);
  }catch{
    child.close();
    notice('The draft could not be opened in another window. It is still here.',true);
  }
};

const projectHooks={
  saved:()=>saved&&!dirty()&&!pending?saved:null,
  getReference:()=>activePhoto&&$('sky-source').value.startsWith('personal:')?$('sky-source').value.slice(9):null,
  showCoverage:(data,runs,label)=>{
    coverage={data,runs};coverageChart=null;
    $('coverage-toggle').hidden=false;
    $('show-coverage').checked=true;
    const tags=[['covered','Covered'],['gap','Outside assessed coverage'],['uncertain','Boundary uncertain']];
    $('coverage-legend').replaceChildren(label+' · ',...tags.map(([key,title])=>{
      const item=document.createElement('span');
      item.className='coverage-key coverage-'+key;
      item.textContent=title;
      return item;
    }));
    renderCoverage();
  },
};
function showProjects(projectId=null,action=null) {
  const projectVersion=projectId===activeProject?.id?activeProject?.viewed_version:null;
  return openProjects({...projectHooks,projectId,projectVersion,action,archive:params.get('archive')});
}
$('photographic-projects').onclick=()=>showProjects(activeProject?.id);
$('browse-projects').onclick=()=>showProjects();
$('coverage-assess').onclick=()=>showProjects(activeProject.id,'coverage');

function chooseCoverage(){
  const selected=coverageSources(assessment).find(([key])=>key===$('coverage-evidence').value);
  if(!selected)return;
  const method=$('coverage-method');
  $('coverage-return').href='/framing?'+fieldQuery({field:assessment.root,open:'framing',show:'coverage',
    projectVersion:activeProject.viewed_version,coverageGeneration:assessment.generation,evidence:selected[0],method:method.value});
  projectHooks.showCoverage(assessment,selected[2].layers[method.value],selected[1]+' · '+method.selectedOptions[0].text);
}
$('coverage-evidence').onchange=$('coverage-method').onchange=chooseCoverage;
async function loadCoverage(){
  if(activeProject.mode!=='physical')return;
  $('coverage-toggle').hidden=false;
  try {
    assessment=await projectWrite('coverage-status',{project:activeProject.id,version:activeProject.viewed_version});
    const requested=params.get('evidence');
    if(params.has('coverageGeneration')&&String(assessment.generation)!==params.get('coverageGeneration'))
      throw Error('Coverage evidence changed. Review the updated assessment for this revision.');
    if(assessment.root!==activeProject.root)throw Error('The requested coverage assessment does not match this saved composition.');
    const sources=coverageSources(assessment);
    if(!sources.length||requested&&!sources.some(([key])=>key===requested)){
      $('coverage-assess').hidden=false;
      $('show-coverage').disabled=true;
      $('coverage-feedback').hidden=false;
      $('coverage-feedback').textContent=requested?'The selected coverage evidence is unavailable for this revision. Review its available assessments.':'Coverage has not been assessed for this revision.';
      return;
    }
    $('coverage-evidence').replaceChildren(...sources.map(([key,label])=>new Option(label,key)));
    if(sources.some(([key])=>key===params.get('evidence')))$('coverage-evidence').value=params.get('evidence');
    if(params.get('method')==='common')$('coverage-method').value='common';
    chooseCoverage();
    $('show-coverage').checked=params.get('show')==='coverage';
    renderCoverage();
  } catch(error) {
    $('show-coverage').disabled=true;
    $('coverage-assess').hidden=false;
    $('coverage-feedback').hidden=false;
    $('coverage-feedback').textContent=error.message;
  }
}

function takeHandoff(){
  const token=location.hash.slice(1);
  if(!detached||!/^[0-9a-f-]{36}$/.test(token))return null;
  const key='framing-handoff-'+token;
  history.replaceState(null,'',location.pathname+location.search);
  try{
    const value=sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    const snapshot=JSON.parse(value);
    const validDraft=d=>d&&Number.isFinite(d.ra_hours)&&d.ra_hours>=0&&d.ra_hours<24&&
      Number.isFinite(d.dec_degrees)&&Math.abs(d.dec_degrees)<90&&
      Number.isFinite(d.pa_deg)&&d.pa_deg>=0&&d.pa_deg<360&&
      (d.mosaic===null||['width_deg','height_deg','overlap'].every(k=>Number.isFinite(d.mosaic?.[k])));
    if(snapshot?.subject===model.reference.id&&snapshot.field===(saved?.field_id??null)&&
       validDraft(snapshot.draft)&&Array.isArray(snapshot.past)&&snapshot.past.length<=30&&snapshot.past.every(validDraft)&&
       typeof snapshot.name==='string'&&snapshot.name.length<=100&&
       Array.isArray(snapshot.view)&&snapshot.view.length===3&&
       snapshot.view.every(axis=>Array.isArray(axis)&&axis.length===3&&axis.every(Number.isFinite))&&
       Number.isFinite(snapshot.fitScale)&&snapshot.fitScale>0&&Number.isFinite(snapshot.zoom)&&
       snapshot.zoom>=zoomLimits[0]&&snapshot.zoom<=zoomLimits[1]&&['field','pan'].includes(snapshot.tool)){
      return snapshot;
    }
  }catch{/* The saved revision is still independently available. */}
  notice('The window opened without the transferred draft. The original window still holds it.',true);
  return null;
}

async function open(){
  try{
    let projectError;
    if(params.has('project')) {
      try {
        const version=params.get('projectVersion');
        activeProject=await getProject({id:params.get('project'),...(version?{version}:{})});
      }
      catch(error){projectError=error.message;}
    }
    if(!params.has('field')&&!params.has('target')&&(!activeProject||params.get('view')==='projects')){
      $('framing-start').hidden=false;
      notice(projectError||(params.has('photoArchive')?'Choose a composition to open the selected archive in Personal FITS.':''),!!projectError);
      const list=await api(route+'?list=1');
      $('framing-library').replaceChildren(...list.compositions.map(field=>{
        const item=document.createElement('li'),link=document.createElement('a');
        link.textContent=field.name+' · R'+field.revision+' · '+field.subject_id;
        link.href='/framing?'+fieldQuery({field:field.field_id,from:params.get('from')||'framing'});
        item.append(link);
        return item;
      }));
      if(!list.compositions.length)$('framing-library').textContent='Save a field to recall it here.';
      if(params.get('view')==='projects')void showProjects(activeProject?.id);
      return;
    }
    if(params.get('show')==='coverage'&&(!activeProject||params.has('field')&&params.get('field')!==activeProject.root))
      throw Error(projectError||'The requested coverage revision could not be verified. Open coverage from its saved project objectives.');
    const field=params.get('field')||activeProject?.root;
    const query=field?{field}:{target:params.get('target')};
    model=await api(route+'?'+new URLSearchParams(query));
    saved=model.field;optics=saved?.optics??model.optics;
    // The chart can show the pole. An oriented field needs a nearby centre.
    const seed={...model.start};
    if(Math.abs(seed.dec_degrees)>=90-1e-9){
      seed.dec_degrees=Math.sign(seed.dec_degrees)*89.95;
      notice('The reference is at a pole. Review the nearby draft centre before saving.');
    }else notice(projectError??'',!!projectError);
    draft={...(saved?.centre??seed),pa_deg:saved?.pa_deg??0,mosaic:requestRegion(saved?.mosaic)};baseline=draft;
    $('subject-name').textContent=model.reference.name;
    $('subject-designation').textContent=model.reference.identifiers[0];
    $('composition-name').value=saved?.name??initialName();
    $('camera').textContent=optics.label;
    $('field-size').textContent=detectorHalfSize(optics).map(x=>(2*Math.atan(x)/radians).toFixed(2)+'°').join(' × ');
    $('optics-source').textContent=optics.provenance;
    showRecall();
    const handoff=takeHandoff();
    let storedOrientation;
    try{storedOrientation=JSON.parse(localStorage.getItem(orientationKey));}
    catch{/* The default view is celestial north. */}
    const project=params.has('project');
    // A new project has no measured photo orientation until its background loads.
    adoptOrientation(handoff?.orientation??(project?{orientation:storedOrientation?.orientation}:storedOrientation));
    if(handoff){
      ({draft,past,view,fitScale,zoom}=handoff);
      $('composition-name').value=handoff.name;
      $(handoff.tool+'-tool').click();
      layerIds.forEach((id,i)=>{$(id).checked=handoff.layers?.[i]===true;});
      mosaic.setLock(handoff.lock===true);
      if(dirty())notice('Draft copied from the original window.');
    }else view=basis(draft.ra_hours,draft.dec_degrees);
    $('workspace').hidden=false;
    arrangeInspector();
    void photography.init({handoff:handoff?.survey,project,reference:activeProject?.reference});
    if(params.has('photoArchive'))void photography.openArchive(params.get('photoArchive'));
    if(activeProject){
      if(!activeProject.reference)$('project-reference-note').hidden=false;
      $('framing-project').hidden=false;
      $('framing-project').textContent=activeProject.name+' · Project R'+activeProject.number+' · '+
        (activeProject.mode==='simulator'?'Holodeck':'Real observatory');
      void loadCoverage();
    }
    new ResizeObserver(([{contentRect}])=>{
      if(!contentRect.width||!contentRect.height)return;
      if(drag&&drag.gesture!=='pan')remember(drag.before);
      drag=null;pinch=null;pointers.clear();
      ({width,height}=contentRect);
      fitScale??=fittedScale();
      svg.setAttribute('viewBox',`0 0 ${width} ${height}`);
      render();refreshStars();
    }).observe(svg);
    syncAppearance();
    if(activeProject&&params.get('open')!=='framing'&&!params.has('show'))void showProjects(activeProject.id);
    const pinned=saved?.mosaic?.panels.find(panel=>panel.field_id===model.selected_panel);
    if(handoff?.panel||pinned)mosaic.choose(handoff?.panel??pinned.number);
    window.addEventListener('storage',event=>{
      if(event.key==='openseestar.workbench.identity.v1.panel-opacity')syncAppearance();
      if(event.key===revisionSignal&&event.newValue){
        try{
          if(JSON.parse(event.newValue).subject===model.reference.id)refreshRevisions();
        }catch{/* Invalid storage events do not affect the draft. */}
      }
    });
    new MutationObserver(syncAppearance).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  }catch(error){notice(error.message,true);}
}
$('show-objects').addEventListener('change',render);
$('show-stars').addEventListener('change',render);
$('sky-info').onclick=event=>{event.preventDefault();$('survey-credits').showModal();};
$('survey-credits').onclose=()=>$('sky-info').focus();
open();

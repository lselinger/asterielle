// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {parsePictureSource} from '/picture-sources.js';
/* One rectangle-based Workbench model. Legacy rows exist only for migration. */
export const KEY='openseestar.workbench-lab.v1',GAP=12,STEP=24,MIN=240;
export const THEMES=['deep-space','mission-control','starship','red-night-vision','holodeck'];
export const TOOLS={telescope:{title:'Telescope',icon:'⌖',minWidth:300,minHeight:288,maxWidth:840,maxHeight:480},weather:{title:'Weather',icon:'☁',minWidth:240,minHeight:240,maxWidth:960,maxHeight:672},targets:{title:'Discover',icon:'✧',minWidth:320,minHeight:288,maxWidth:1200,maxHeight:600},preview:{title:'Image viewer',icon:'▣',minWidth:360,minHeight:300,maxWidth:1800,maxHeight:768},plan:{title:'Tonight’s plan',icon:'≡',minWidth:300,minHeight:264,maxWidth:1000,maxHeight:600},notes:{title:'Session notes',icon:'✎',minWidth:260,minHeight:240,maxWidth:960,maxHeight:600}};
TOOLS.remote={title:'Remote Control',icon:'⌖',minWidth:300,minHeight:480,maxWidth:1060,maxHeight:900};
TOOLS.catalogue={title:'Catalogue',icon:'✧',minWidth:320,minHeight:300,maxWidth:1200,maxHeight:720,href:'/planner#explore'};
TOOLS.equipment={title:'Equipment',icon:'⌖',minWidth:300,minHeight:264,maxWidth:1000,maxHeight:720,href:'/?classic=1#equipment'};
TOOLS.pulse={title:'Pulse',icon:'∿',href:'/pulse',minWidth:300,minHeight:252,maxWidth:1800,maxHeight:1000};
TOOLS['live-camera']={title:'Live Camera',icon:'▣',minWidth:300,minHeight:480,maxWidth:1400,maxHeight:1000};
TOOLS.trajectory={title:'Celestial Trajectory',icon:'⌁',minWidth:300,minHeight:264,maxWidth:1600,maxHeight:720};
TOOLS['photographic-project']={title:'Photographic Project',icon:'◇',minWidth:300,minHeight:312,maxWidth:920,maxHeight:720};
const optionalTools=['remote','catalogue','equipment','pulse','live-camera','trajectory','photographic-project'];
// The added built-in instrument takes its own slot. Existing viewer capacity stays intact.
const MAX_TOOLS=24;
export const toolType=id=>/^preview-[a-z0-9-]{1,40}$/.test(id)?'preview':id;
export const toolFor=id=>Object.hasOwn(TOOLS,toolType(id))?TOOLS[toolType(id)]:null;

const finite=(v,min,max)=>Number.isFinite(v)&&v>=min&&v<=max;
const copy=r=>({x:r.x,y:r.y,width:r.width,height:r.height});
export function collides(a,b,gap=GAP){return a.x<b.x+b.width+gap-.1&&a.x+a.width+gap>b.x+.1&&a.y<b.y+b.height+gap-.1&&a.y+a.height+gap>b.y+.1;}
export const shown=state=>state.order.filter(id=>state.status[id]==='shown');
export function validPosition(state,id,r){return finite(r.x,0,20000)&&finite(r.y,0,20000)&&shown(state).every(k=>k===id||!collides(r,state.widgets[k]));}
export function limits(id,available=Infinity){const t=toolFor(id);return {width:Math.min(t.minWidth,available),height:t.minHeight};}
const pictureBorder=10;
const layoutLimit=20000;

export function fitPictureRect(rect,aspect,{edge='se',width=rect.width}={}){
 const minWidth=Math.max(150,(150-pictureBorder)*aspect+pictureBorder);
 const maxWidth=Math.min(layoutLimit,(layoutLimit-pictureBorder)*aspect+pictureBorder,
   edge.includes('w')?rect.x+rect.width:Infinity,edge.includes('n')?(rect.y+rect.height-pictureBorder)*aspect+pictureBorder:Infinity);
 const fittedWidth=Math.max(minWidth,Math.min(maxWidth,width));
 const height=(fittedWidth-pictureBorder)/aspect+pictureBorder;
 return {
  x:Math.max(0,edge.includes('w')?rect.x+rect.width-fittedWidth:rect.x),
  y:Math.max(0,edge.includes('n')?rect.y+rect.height-height:rect.y),
  width:fittedWidth,height,
 };
}
export function constrain(id,r,picture=false){const min=picture?{width:150,height:150}:limits(id);return {x:Math.max(0,Math.min(20000,r.x)),y:Math.max(0,Math.min(20000,r.y)),width:Math.max(min.width,Math.min(picture?layoutLimit:4096,r.width)),height:Math.max(min.height,Math.min(picture?layoutLimit:8192,r.height))};}
export function snap(state,id,input,{resize=false,edge='se',aspect=null,inset=38,chrome=280}={}){
 let r=constrain(id,input);const raw=copy(r),others=shown(state).filter(k=>k!==id).map(k=>state.widgets[k]);
 const nearest=(v,values)=>values.filter(n=>n>=0&&Math.abs(n-v)<=14).sort((a,b)=>Math.abs(a-v)-Math.abs(b-v))[0];
 if(!resize){
  const x=nearest(r.x,others.flatMap(o=>[o.x,o.x+o.width+GAP,o.x-r.width-GAP,o.x+o.width-r.width]));
  const y=nearest(r.y,others.flatMap(o=>[o.y,o.y+o.height+GAP,o.y-r.height-GAP,o.y+o.height-r.height]));
  r.x=x??Math.round(r.x/STEP)*STEP;r.y=y??Math.round(r.y/STEP)*STEP;
 }else{
  const right=r.x+r.width,bottom=r.y+r.height;
  if(/[ew]/.test(edge)){
   const moving=edge.includes('w')?r.x:right;
   const aligned=nearest(moving,others.flatMap(o=>[o.x,o.x+o.width,o.x-GAP,o.x+o.width+GAP]));
   const end=aligned??Math.round(moving/STEP)*STEP;
   if(edge.includes('w')){r.x=end;r.width=right-end;}else r.width=end-r.x;
  }
  if(/[ns]/.test(edge)&&!aspect){
   const moving=edge.includes('n')?r.y:bottom;
   const aligned=nearest(moving,others.flatMap(o=>[o.y,o.y+o.height,o.y-GAP,o.y+o.height+GAP]));
   const end=aligned??Math.round(moving/STEP)*STEP;
   if(edge.includes('n')){r.y=end;r.height=bottom-end;}else r.height=end-r.y;
  }
  r=constrain(id,r);
  if(aspect){r.height=(r.width-inset)/aspect+chrome;if(edge.includes('n'))r.y=bottom-r.height;}
 }
 return {rect:r,raw};
}
/* Find the nearest gap using existing panel boundaries; never mutate a neighbor. */
export function settle(state,id,proposal,{fallback=state.widgets[id],radius=640,picture=false}={}){
 const r=constrain(id,proposal,picture);if(validPosition(state,id,r))return r;
 const others=shown(state).filter(k=>k!==id).map(k=>state.widgets[k]);
 const xs=[r.x,0,...others.flatMap(o=>[o.x-r.width-GAP,o.x+o.width+GAP,o.x,o.x+o.width-r.width])];
 const ys=[r.y,0,...others.flatMap(o=>[o.y-r.height-GAP,o.y+o.height+GAP,o.y,o.y+o.height-r.height])];
 let best=null,distance=Infinity;
 for(const x of new Set(xs))for(const y of new Set(ys)){
  const d=(x-r.x)**2+(y-r.y)**2;if(d>=distance||d>radius**2)continue;
  const candidate={...r,x,y};if(validPosition(state,id,candidate)){best=candidate;distance=d;}
 }
 return best||(fallback&&validPosition(state,id,fallback)?copy(fallback):null);
}
export function defaults(width=1200){
 const state={version:2,theme:'deep-space',compact:false,notes:'',widgets:{},order:Object.keys(TOOLS),status:{},viewers:{},maximized:{}};
 for(const [id,t]of Object.entries(TOOLS)){
  const sizes={telescope:[360,384],weather:[528,552],targets:[384,432],preview:[600,456],plan:[360,360],notes:[336,336],remote:[528,696],'live-camera':[660,540],catalogue:[456,432],equipment:[360,336],pulse:[640,528],trajectory:[660,440],'photographic-project':[384,408]},[ideal,h]=sizes[id],w=Math.max(toolFor(id).minWidth,Math.min(ideal,width-48));
  state.widgets[id]={x:0,y:0,width:w,height:h};state.status[id]='removed';if(id==='notes'||optionalTools.includes(id))continue;
  const candidates=[{x:0,y:0},...shown(state).flatMap(k=>{const r=state.widgets[k];return [{x:r.x+r.width+GAP,y:r.y},{x:0,y:r.y+r.height+GAP}];})].filter(r=>r.x+w<=Math.max(width,w));
  const position=candidates.sort((a,b)=>a.y-b.y||a.x-b.x).find(r=>validPosition(state,id,{...r,width:w,height:h}));
  state.widgets[id]={...(position||{x:0,y:Math.max(0,...shown(state).map(k=>state.widgets[k].y+state.widgets[k].height))+GAP}),width:w,height:h};state.status[id]='shown';
 }
 return state;
}
export function addViewer(state){let n=2;while(state.status['preview-'+n])n++;if(state.order.length>=MAX_TOOLS)return null;const id='preview-'+n;state.order.push(id);state.widgets[id]={x:0,y:0,width:600,height:456};state.status[id]='removed';state.viewers[id]={};restore(state,id);return id;}
export function hide(state,id,status){if(toolFor(id))state.status[id]=status;}
export function restore(state,id,position=null){
 if(!toolFor(id))return false;
 const r=state.widgets[id],placed=settle(state,id,{...r,...position},{fallback:null,radius:30000,picture:toolType(id)==='preview'});
 if(!placed)return false;state.widgets[id]=placed;state.status[id]='shown';return true;
}
export function place(state,id,proposal,options={}){
 const picture=Boolean(options.picture);
 const snapped=picture?(options.resize?proposal:snap(state,id,proposal,options).rect):snap(state,id,proposal,options).rect;
 // Picture resize keeps its exact dimensions. Search the canvas for a clear
 // location before falling back, even when the original row cannot hold it.
 const resolved=settle(state,id,picture?{...snapped,width:proposal.width,height:proposal.height}:snapped,
                       {radius:picture?30000:options.resize?96:640,picture});
 if(!resolved)return false;const changed=['x','y','width','height'].some(k=>resolved[k]!==state.widgets[id][k]);state.widgets[id]=resolved;delete state.maximized[id];return changed;
}
export function boundedPictureResize(state,id,before,proposal,edge,aspect){
 if(validPosition(state,id,proposal))return proposal;
 let lo=0,hi=1;
 for(let i=0;i<18;i++){
  const f=(lo+hi)/2;
  const rect=fitPictureRect(before,aspect,{edge,width:before.width+(proposal.width-before.width)*f});
  if(validPosition(state,id,rect))lo=f;else hi=f;
 }
 return lo?fitPictureRect(before,aspect,{edge,width:before.width+(proposal.width-before.width)*lo}):before;
}

export function resizeRect(id,rect,edge,dx,dy,{aspect=null,inset=38,chrome=280,picture=false}={}){
 if(picture){
  const horizontal=edge.includes('w')?-dx:dx;
  const vertical=(edge.includes('n')?-dy:dy)*aspect;
  const delta=!/[ew]/.test(edge)?vertical:!/[ns]/.test(edge)?horizontal:
   (horizontal+vertical/(aspect*aspect))/(1+1/(aspect*aspect));
  return fitPictureRect(rect,aspect,{edge,width:rect.width+delta});
 }
 const r=copy(rect),min=limits(id),right=r.x+r.width,bottom=r.y+r.height;
 if(edge.includes('e'))r.width=Math.max(min.width,r.width+dx);
 if(edge.includes('w')){r.width=Math.max(min.width,Math.min(right,r.width-dx));r.x=right-r.width;}
 if(edge.includes('s'))r.height=Math.max(min.height,r.height+dy);
 if(edge.includes('n')){r.height=Math.max(min.height,Math.min(bottom,r.height-dy));r.y=bottom-r.height;}
 if(aspect){
  if(!/[ew]/.test(edge)||Math.abs(dy*aspect)>Math.abs(dx))r.width=Math.max(min.width,(r.height-chrome)*aspect+inset);
  r.height=(r.width-inset)/aspect+chrome;
  if(edge.includes('w'))r.x=right-r.width;if(edge.includes('n'))r.y=bottom-r.height;
 }
 return constrain(id,r);
}
export function nudge(state,id,key,resize=false,image={}){
 const dx=key==='ArrowRight'?STEP:key==='ArrowLeft'?-STEP:0,dy=key==='ArrowDown'?STEP:key==='ArrowUp'?-STEP:0,r=state.widgets[id];
 return place(state,id,resize?resizeRect(id,r,'se',dx,dy,image):{...r,x:r.x+dx,y:r.y+dy},{resize,...image});
}
export function toggleMaximum(state,id,width,height,image={}){
 const old=state.maximized[id];if(old){const r=settle(state,id,old);if(r){state.widgets[id]=r;delete state.maximized[id];return true;}return false;}
 const before=copy(state.widgets[id]),t=toolFor(id);let proposed={...before,width:Math.max(t.minWidth,Math.min(width-24,t.maxWidth)),height:Math.max(t.minHeight,Math.min(height-80,t.maxHeight))};
 if(image.aspect){proposed.width=Math.max(t.minWidth,Math.min(width-24,(height-image.chrome-100)*image.aspect+image.inset));proposed.height=(proposed.width-image.inset)/image.aspect+image.chrome;}
 const r=settle(state,id,proposed,{radius:640});if(!r||JSON.stringify(r)===JSON.stringify(before))return false;
 state.maximized[id]=before;state.widgets[id]=r;return true;
}
export function migrate(value,width=1200){
 if(value.version===2){
  for(const id of optionalTools)if(Array.isArray(value.order)&&!value.order.includes(id)){
   const {minWidth,minHeight}=TOOLS[id];
   const [width,height]=id==='pulse'?[640,528]:id==='photographic-project'?[384,408]:[minWidth,minHeight];
   value={...value,order:[...value.order,id],widgets:{...value.widgets,[id]:{x:0,y:0,width,height}},status:{...value.status,[id]:'removed'}};
  }
  return validate(value);
 }
 const old=validateLegacy(value),state={version:2,theme:old.theme,compact:old.compact,notes:old.notes,viewers:old.viewers,widgets:{},order:[],status:old.status,maximized:{}};
 let y=0;for(const row of old.rows){let x=0,height=row.height*12;const rowWidth=Math.min(width,row.width||width),sum=row.tools.reduce((n,id)=>n+old.weights[id],0),usable=rowWidth-GAP*(row.tools.length-1);
  for(const id of row.tools){const t=toolFor(id),w=Math.max(t.minWidth,usable*old.weights[id]/sum),v=old.viewers[id],h=v?.width?Math.max(height,(w-38)/(v.angle%180?v.height/v.width:v.width/v.height)+300):height;
   state.widgets[id]={x,y,width:w,height:Math.max(t.minHeight,h)};state.order.push(id);x+=w+GAP;height=Math.max(height,h);}
  y+=height+GAP;
 }
 for(const id of Object.keys(old.status))if(!state.widgets[id]){state.widgets[id]={x:0,y,width:toolFor(id).minWidth,height:toolFor(id).minHeight};state.order.push(id);}
 return migrate(state,width);
}
export function consolidateEquipment(state){
 const slot=state.status.telescope;
 if(!slot)return state;
 const existing=state.status.equipment;
 // Keep an intentionally placed Equipment panel. Otherwise inherit the old Telescope slot.
 const inherit=existing!=='shown'&&(slot==='shown'||existing==='removed'&&slot==='minimized');
 if(inherit){
  state.widgets.equipment=state.widgets.telescope;
  state.status.equipment=slot;
  if(state.maximized.telescope)state.maximized.equipment=state.maximized.telescope;
  else delete state.maximized.equipment;
  state.order=state.order.filter(id=>id!=='equipment').map(id=>id==='telescope'?'equipment':id);
 }else state.order=state.order.filter(id=>id!=='telescope');
 delete state.widgets.telescope;delete state.status.telescope;delete state.maximized.telescope;
 return state;
}
export function validate(value){
 if(!value||value.version!==2||!THEMES.includes(value.theme)||typeof value.compact!=='boolean'||typeof value.notes!=='string'||value.notes.length>4000||!Array.isArray(value.order)||value.order.length>MAX_TOOLS||new Set(value.order).size!==value.order.length||(!value.order.includes('telescope')&&!value.order.includes('equipment')||Object.keys(TOOLS).filter(id=>id!=='telescope'&&!optionalTools.includes(id)).some(id=>!value.order.includes(id))))throw Error('Invalid Workbench layout');
 const widgets={},status={},viewers={},maximized={};
 for(const id of value.order){
  if(!toolFor(id)||!['shown','minimized','removed'].includes(value.status?.[id]))throw Error('Invalid instrument');const r=value.widgets?.[id];
  if(!r||!finite(r.x,0,20000)||!finite(r.y,0,20000)||!finite(r.width,toolType(id)==='preview'?150:240,toolType(id)==='preview'?layoutLimit:4096)||!finite(r.height,toolType(id)==='preview'?150:240,toolType(id)==='preview'?layoutLimit:8192))throw Error('Invalid instrument rectangle');widgets[id]=copy(r);status[id]=value.status[id];
  const v=value.viewers?.[id];if(v){if(toolType(id)!=='preview'||typeof v!=='object')throw Error('Invalid image viewer');const next={};
   if(v.image!==undefined){if(typeof v.image!=='string'||!/^[-a-zA-Z0-9_]{1,120}$/.test(v.image))throw Error('Invalid saved image');next.image=v.image;}
   if(v.binding!==undefined){if(!parsePictureSource(v.binding))throw Error('Invalid Picture Frame source');next.binding=v.binding;}
   if(v.mode!==undefined){if(!['actual','artistic'].includes(v.mode))throw Error('Invalid stack presentation');next.mode=v.mode;}
   if(v.strength!==undefined){if(!finite(v.strength,-60,60))throw Error('Invalid display stretch');next.strength=v.strength;}
   for(const [key,min,max]of [['angle',0,270],['zoom',1,8],['panX',-100000,100000],['panY',-100000,100000],['x',-4,4],['y',-4,4],['width',1,100000],['height',1,100000]])if(v[key]!==undefined){if(!finite(v[key],min,max)||key==='angle'&&v[key]%90)throw Error('Invalid viewing geometry');next[key]=v[key];}viewers[id]=next;
  }
  const m=value.maximized?.[id];if(m){if(!finite(m.x,0,20000)||!finite(m.y,0,20000)||!finite(m.width,240,4096)||!finite(m.height,240,8192))throw Error('Invalid restore rectangle');maximized[id]=copy(m);}
 }
 const result={version:2,theme:value.theme,compact:value.compact,notes:value.notes,widgets,status,viewers,maximized,order:[...value.order]};
 if(shown(result).some(id=>!validPosition(result,id,widgets[id])))throw Error('Saved instruments overlap');return result;
}
function validateLegacy(value){
 if(!value||value.version!==1||!THEMES.includes(value.theme)||typeof value.compact!=='boolean'||typeof value.notes!=='string'||value.notes.length>4000||!Array.isArray(value.rows)||value.rows.length>18)throw Error('Invalid lab layout');
 const seen=new Set(),rows=new Set();
 for(const row of value.rows){
  if(!row||typeof row.id!=='string'||!/^r[a-z0-9-]{1,40}$/.test(row.id)||rows.has(row.id)||!Array.isArray(row.tools)||!row.tools.length||row.tools.length>6||!Number.isInteger(row.height)||row.height<20||row.height>256)throw Error('Invalid lab row');
  if(row.width!==undefined&&(!Number.isFinite(row.width)||row.width<120||row.width>10000))throw Error('Invalid lab row width');
  rows.add(row.id);
  for(const id of row.tools){if(!toolFor(id)||seen.has(id))throw Error('Invalid lab tool');seen.add(id);}
 }
 const ids=Object.keys(value.status||{});if(ids.length>18||Object.keys(TOOLS).filter(id=>!optionalTools.includes(id)).some(id=>!ids.includes(id))||ids.some(id=>!toolFor(id))||[...seen].some(id=>!ids.includes(id)))throw Error('Invalid instrument instances');
 for(const id of ids){
  if(!['shown','minimized','removed'].includes(value.status?.[id])||!Number.isFinite(value.weights?.[id])||value.weights[id]<.01||value.weights[id]>12||seen.has(id)!==(value.status[id]==='shown'))throw Error('Invalid lab tool state');
 }
 const stashed={};for(const [id,s]of Object.entries(value.stashed||{})){
  if(!ids.includes(id)||value.status[id]==='shown'||!s||!/^r[a-z0-9-]{1,40}$/.test(s.row)||![s.index,s.rowIndex,s.height].every(Number.isInteger)||s.index<0||s.index>6||s.rowIndex<0||s.rowIndex>18||s.height<20||s.height>256)throw Error('Invalid restored position');
  if(s.width!==undefined&&(!Number.isFinite(s.width)||s.width<120||s.width>10000))throw Error('Invalid restored width');
  stashed[id]={row:s.row,index:s.index,rowIndex:s.rowIndex,height:s.height,...(s.width!==undefined?{width:s.width}:{})};
 }
 const maximized={};for(const [id,s]of Object.entries(value.maximized||{})){
  if(!ids.includes(id)||!s||!/^r[a-z0-9-]{1,40}$/.test(s.row)||![s.index,s.rowIndex,s.height].every(Number.isInteger)||s.index<0||s.index>6||s.rowIndex<0||s.rowIndex>18||s.height<20||s.height>256||!Number.isFinite(s.weight)||s.weight<.01||s.weight>12||s.width!==undefined&&(!Number.isFinite(s.width)||s.width<120||s.width>10000))throw Error('Invalid maximum restore state');
  maximized[id]={row:s.row,index:s.index,rowIndex:s.rowIndex,height:s.height,weight:s.weight,...(s.width!==undefined?{width:s.width}:{})};
 }
 const viewers={};for(const [id,v]of Object.entries(value.viewers||{})){if(!ids.includes(id)||toolType(id)!=='preview'||!v||typeof v!=='object')throw Error('Invalid image viewer');const next={};if(v.image!==undefined){if(typeof v.image!=='string'||!/^[-a-zA-Z0-9_]{1,120}$/.test(v.image))throw Error('Invalid saved image');next.image=v.image;}for(const [key,min,max]of [['angle',0,270],['zoom',1,8],['panX',-100000,100000],['panY',-100000,100000],['x',-4,4],['y',-4,4],['width',1,100000],['height',1,100000]])if(v[key]!==undefined){if(!Number.isFinite(v[key])||v[key]<min||v[key]>max||key==='angle'&&v[key]%90)throw Error('Invalid viewing geometry');next[key]=v[key];}viewers[id]=next;}
 return {version:1,theme:value.theme,compact:value.compact,notes:value.notes,stashed,maximized,viewers,rows:value.rows.map(r=>({id:r.id,tools:[...r.tools],height:r.height,...(r.width!==undefined?{width:r.width}:{})})),weights:Object.fromEntries(ids.map(id=>[id,value.weights[id]])),status:Object.fromEntries(ids.map(id=>[id,value.status[id]]))};
}

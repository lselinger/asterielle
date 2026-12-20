// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {pictureFrame,libraryFrame} from '/picture-frame.js';
import {boundPicture,parsePictureSource} from '/picture-sources.js';
import {pictureSourcePicker} from '/picture-source-picker.js';

const archiveKey='asterielle.picture-archive',viewKey='asterielle.picture-window-view';
let binding='follow',initialView=null;
try{
 const archived=sessionStorage.getItem(archiveKey);
 const source=parsePictureSource(archived);
 if(source&&archived)binding=source.kind==='recorded'?'recorded:'+source.id:archived;
 initialView=JSON.parse(sessionStorage.getItem(viewKey));
}catch{}

let library=null,captures=null,active=null,inventoryAt=0,generation=0;
const extras=document.createElement('details');
extras.className='wb-image-picker';
const heading=document.createElement('summary');
heading.textContent='Image source';
extras.append(heading);
const picker=pictureSourcePicker({label:'Image source',binding:()=>binding,change(value){
 if(!parsePictureSource(value)||value===binding)return;
 binding=value;
 ++generation;
 try{sessionStorage.setItem(archiveKey,value);}catch{}
 frame.update({});
 picker.update(library,captures,active);
 void refresh();
}});
extras.append(picker.root);
const frame=pictureFrame(document.getElementById('frame'),{
 popout:true,preview:libraryFrame,initialView,menuExtras:extras,
 saveView(view){
  try{sessionStorage.setItem(viewKey,JSON.stringify(view));}catch{}
  window.opener?.postMessage({kind:'asterielle-picture-view',binding,view},location.origin);
 }
});
async function read(url){
 const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(6000)});
 if(response.status===401)location.replace('/access?return=/picture-frame');
 if(!response.ok)throw Error('Picture source unavailable');
 return response.json();
}
let timer=null, pending=false, closed=false;
async function refresh(){
 clearTimeout(timer);
 if(pending)return;
 pending=true;
 const turn=generation,selected=binding;
 try {
  if(Date.now()-inventoryAt>10000){
   const [nextLibrary,nextCaptures]=await Promise.allSettled([
    read('/api/observe/v1/library'),read('/api/captures/v1')
   ]);
   if(nextLibrary.status==='fulfilled')library=nextLibrary.value;
   if(nextCaptures.status==='fulfilled')captures=nextCaptures.value.captures||[];
   inventoryAt=Date.now();
  }
  const kind=parsePictureSource(selected)?.kind;
  let product=boundPicture(selected,library,captures,active);
  if(kind==='follow'||kind==='recorded'&&!product){
   active=await read('/api/observe/v1');
   product=boundPicture(selected,library,captures,active)||boundPicture(selected,null,null,active);
  }
  if(turn!==generation)return;
  picker.update(library,captures,active);
  frame.update(product||{});
 }catch{
  // Keep the last verified picture while the observatory reconnects.
 }finally{
  pending=false;
  const following=['follow','recorded'].includes(parsePictureSource(binding)?.kind);
  if(!closed)timer=setTimeout(refresh,turn!==generation?0:document.hidden?10000:following?1000:10000);
 }
}
window.addEventListener('pagehide',()=>{closed=true;clearTimeout(timer);});
window.addEventListener('pageshow',()=>{if(closed){closed=false;void refresh();}});
refresh();

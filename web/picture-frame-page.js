// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {pictureFrame,libraryFrame} from '/picture-frame.js';
import {boundPicture,parsePictureSource} from '/picture-sources.js';

const archiveKey='asterielle.picture-archive',viewKey='asterielle.picture-window-view';
let binding='follow',initialView=null;
try{
 const archived=sessionStorage.getItem(archiveKey);
 const source=parsePictureSource(archived);
 if(source&&archived)binding=source.kind==='recorded'?'recorded:'+source.id:archived;
 initialView=JSON.parse(sessionStorage.getItem(viewKey));
}catch{}
const frame=pictureFrame(document.getElementById('frame'),{
 popout:true,preview:libraryFrame,initialView,
 saveView(view){
  try{sessionStorage.setItem(viewKey,JSON.stringify(view));}catch{}
  window.opener?.postMessage({kind:'asterielle-picture-view',binding,view},location.origin);
 }
});
let library=null,captures=null,libraryAt=0;
const kind=parsePictureSource(binding)?.kind;
async function read(url){
 const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(6000)});
 if(response.status===401)location.replace('/access?return=/picture-frame');
 if(!response.ok)throw Error('Picture source unavailable');
 return response.json();
}
async function refresh(){
 let next=700;
 try {
  if(kind==='follow'){
   frame.update(boundPicture(binding,null,null,await read('/api/observe/v1')));
  }else if(kind==='capture'){
   captures||=(await read('/api/captures/v1')).captures||[];
   frame.update(boundPicture(binding,null,captures,null)||{});
   return;
  }else{
   if(!library||Date.now()-libraryAt>3500){
    library=await read('/api/observe/v1/library');
    libraryAt=Date.now();
   }
   let product=boundPicture(binding,library,null,null);
   if(!product&&kind==='recorded')product=boundPicture(binding,library,null,await read('/api/observe/v1'));
   if(product)frame.update(product);
   if(product&&(kind!=='recorded'||product.recorded_outcome))return;
  }
 }catch{next=1800;}
 setTimeout(refresh,document.hidden?Math.max(next,2200):next);
}
refresh();

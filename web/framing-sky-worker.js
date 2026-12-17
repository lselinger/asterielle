// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {hipsAddress, parentAddress, tileArea, toICRS} from '/framing-hips.js';

const tiles=new Map(), memoryLimit=32; // One MiB per decoded RGBA tile.
const unavailable=new Map(), networkLimit=new Map();
const pause=()=>new Promise(resolve=>setTimeout(resolve,0));
let job, active=0;

function key(request, order, index){
  return request.source+'-'+order+'-'+index;
}
function available(request, order, index){
  const id=key(request,order,index), entry=tiles.get(id);
  if(!entry)return null;
  if(entry.expires&&entry.expires<=Date.now()/1000){
    tiles.delete(id);
    return null;
  }
  return entry.pixels;
}
function remember(request, order, index, entry){
  const id=key(request,order,index);
  tiles.delete(id);
  tiles.set(id,entry);
  while(tiles.size>memoryLimit)tiles.delete(tiles.keys().next().value);
}

async function addresses(request){
  const {width,height,step,order}=request;
  const [centre,right,up]=request.view.map(toICRS);
  const indices=new Float64Array(width*height);
  const demand=new Map();
  for(let row=0,k=0;row<height;row++){
    const dy=(height/2-row-.5)*request.yStep;
    const x=centre[0]+dy*up[0],y=centre[1]+dy*up[1],z=centre[2]+dy*up[2];
    for(let col=0;col<width;col++,k++){
      const dx=(col+.5-width/2)*step;
      const address=hipsAddress(x+dx*right[0],y+dx*right[1],z+dx*right[2],order);
      indices[k]=address;
      if(request.preview)continue;
      const tile=Math.floor(address/tileArea);
      if(!demand.has(tile))demand.set(tile, dx*dx+dy*dy);
      else demand.set(tile,Math.min(demand.get(tile),dx*dx+dy*dy));
    }
    if(row%20===19){
      await pause();
      if(job!==request)return;
    }
  }
  request.indices=indices;
  request.demand=[...demand].sort((a,b)=>a[1]-b[1]).map(([index])=>index);
}
function renderSoon(request){
  if(request.rendering){
    request.redraw=true;
    return;
  }
  request.rendering=true;
  setTimeout(async()=>{
    if(job!==request)return;
    request.redraw=false;
    const {width,height,order,indices}=request;
    const image=new Uint32Array(indices.length);
    // Resolve each available tile once per frame, including ancestors.
    const lookups=Array.from({length:order+1},()=>new Map());
    const used=new Set();
    let drawn=0, coarse=0;
    for(let row=0,k=0;row<height;row++){
      for(let col=0;col<width;col++,k++){
        let address=indices[k];
        for(let level=order;level>=0;level--){
          const index=Math.floor(address/tileArea), map=lookups[level];
          let pixels=map.get(index);
          if(pixels===undefined){
            pixels=available(request,level,index);
            map.set(index,pixels);
            if(pixels)used.add(key(request,level,index));
          }
          if(pixels){
            image[k]=pixels[address%tileArea];
            drawn++;
            if(level!==order)coarse++;
            break;
          }
          address=parentAddress(address);
        }
      }
      if(row%45===44){
        await pause();
        if(job!==request)return;
      }
    }
    for(const id of used){
      const entry=tiles.get(id);
      if(entry){tiles.delete(id);tiles.set(id,entry);}
    }
    postMessage({kind:'frame',id:request.id,width,height,drawn,coarse,
      pending:request.pending||request.redraw,order,image:image.buffer},[image.buffer]);
    request.rendering=false;
    if(request.redraw)renderSoon(request);
  },request.preview?0:25);
}

async function loadTile(request, order, index){
  const id=key(request,order,index);
  if(available(request,order,index))return;
  const missKey=request.mode+'-'+id;
  if((unavailable.get(missKey)||0)>Date.now())return;
  // Only one browser view owns a queue. A new view cancels its old reads.
  // Include a timeout so a stalled regional request cannot occupy the queue.
  let response;
  if(request.mode==='online'&&(networkLimit.get(request.source)||0)>Date.now())return;
  while(job===request&&active>=2)await new Promise(resolve=>setTimeout(resolve,40));
  if(job!==request)return;
  active++;
  try{
    response=await fetch('/api/framing/v1/sky/'+request.source+'/'+order+'/'+index,{
      cache:'no-store',headers:{'X-Asterielle-Survey':request.mode},
      signal:AbortSignal.any([request.controller.signal,AbortSignal.timeout(11000)]),
    });
    if(!response.ok){
      const retry=Number(response.headers.get('Retry-After'))||0;
      if(response.status===429&&retry>1)networkLimit.set(request.source,Date.now()+retry*1000);
      // A short 429 can also mean a second browser is already downloading this tile.
      throw new Error(response.status===429&&retry<=1?'busy':'unavailable');
    }
    const blob=await response.blob();
    if(job!==request)return;
    const bitmap=await createImageBitmap(blob,{imageOrientation:'none'});
    try{
      if(job!==request)return;
      if(bitmap.width!==512||bitmap.height!==512)throw new Error('Unexpected tile dimensions');
      const surface=new OffscreenCanvas(512,512);
      const context=surface.getContext('2d',{willReadFrequently:true});
      context.drawImage(bitmap,0,0);
      const {data}=context.getImageData(0,0,512,512);
      for(let i=0;i<data.length;i+=4){
        data[i]=stretch[data[i]];data[i+1]=stretch[data[i+1]];data[i+2]=stretch[data[i+2]];
      }
      remember(request,order,index,{pixels:new Uint32Array(data.buffer),expires:Number(response.headers.get('X-Sky-Expires'))});
      postMessage({kind:'tile',id:request.id,origin:response.headers.get('X-Sky-Origin'),bytes:blob.size});
      renderSoon(request);
    }finally{bitmap.close();}
  }catch(error){
    if(job!==request)return;
    if(error.message==='busy')return 'busy';
    unavailable.set(missKey,Date.now()+(request.mode==='cache'?3000:30000));
    if(unavailable.size>128)unavailable.delete(unavailable.keys().next().value);
  }finally{active--;}
}
const stretch=Uint8Array.from({length:256},(_,n)=>Math.round(255*Math.asinh(n/35)/Math.asinh(255/35)));

async function fetchLevel(request, order, indices){
  const queue=indices.slice();
  async function consume(){
    while(job===request&&queue.length){
      const index=queue.shift();
      if(await loadTile(request,order,index)==='busy'){
        await new Promise(resolve=>setTimeout(resolve,1000));
        if(job===request)await loadTile(request,order,index);
      }
    }
  }
  await Promise.all([consume(),consume()]);
}

onmessage=async({data})=>{
  job?.controller.abort();
  job=null;
  if(data.clear){tiles.clear();unavailable.clear();}
  if(!data.source)return;
  const request={...data,controller:new AbortController(),pending:!data.preview};
  job=request;
  await addresses(request);
  if(job!==request)return;
  renderSoon(request);
  if(request.preview)return;
  const {order,demand}=request;
  const parent=Math.max(0,order-2), divisor=4**(order-parent);
  // Avoid an overview download when the entire requested resolution is already warm.
  const missing=demand.filter(index=>!available(request,order,index));
  if(parent!==order&&missing.length){
    await fetchLevel(request,parent,[...new Set(missing.map(i=>Math.floor(i/divisor)))]);
  }
  await fetchLevel(request,order,demand);
  if(job!==request)return;
  request.pending=false;
  renderSoon(request);
};

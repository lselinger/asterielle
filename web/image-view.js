// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Display geometry only. This component neither fetches images nor controls devices. */
const installed=new WeakSet();
export function installImageView(image,{context=()=>image.alt||'Image display',contextNodes=[],initialState={},onChange=()=>{},onGeometry=()=>{},imageAspect=false}={}){
 if(!image||installed.has(image))return;installed.add(image);
 const shell=document.createElement('div');shell.className='image-view-shell';image.before(shell);
 const viewport=document.createElement('div');viewport.className='image-view-viewport';shell.append(viewport);viewport.append(image);viewport.tabIndex=0;viewport.setAttribute('role','region');viewport.setAttribute('aria-label',(image.alt||'Image')+' · display-only viewer. Plus/minus zoom, arrows pan, Home fits.');image.draggable=false;
 const tools=document.createElement('div');tools.className='image-view-tools';tools.setAttribute('role','group');tools.setAttribute('aria-label','Image presentation · display only');viewport.after(tools);
 const status=document.createElement('output');status.setAttribute('aria-live','polite');
 let angle=[0,90,180,270].includes(initialState.angle)?initialState.angle:0,zoom=Math.max(1,Math.min(8,initialState.zoom||1)),panX=Number(initialState.panX)||0,panY=Number(initialState.panY)||0,drag=null,issue='';
 let lastGeometry='',lastState='';
 const caption=document.createElement('p');caption.className='image-view-caption';caption.textContent=image.alt||'Image display';viewport.before(caption);
 function paint(){
  caption.textContent=context();viewport.setAttribute('aria-label',caption.textContent+' · Display-only viewer. Plus/minus zoom, arrows pan, Home fits.');
  if(!image.isConnected)return;
  const hidden=image.hidden||!image.naturalWidth;shell.hidden=viewport.hidden=tools.hidden=hidden;if(hidden)return;
  const swapped=angle%180!==0,w=image.naturalWidth,h=image.naturalHeight;
  if(imageAspect&&document.fullscreenElement!==shell)viewport.style.aspectRatio=(swapped?h:w)+' / '+(swapped?w:h);
  const geometry=[w,h,angle].join(':');if(lastGeometry!==geometry){lastGeometry=geometry;onGeometry(w,h,angle);}
  const box=viewport.getBoundingClientRect();if(!box.width||!box.height)return;
  const scale=Math.min(box.width/(swapped?h:w),box.height/(swapped?w:h))*zoom;
  const limitX=Math.max(0,((swapped?h:w)*scale-box.width)/2),limitY=Math.max(0,((swapped?w:h)*scale-box.height)/2);
  panX=Math.max(-limitX,Math.min(limitX,panX));panY=Math.max(-limitY,Math.min(limitY,panY));
  image.style.width=w*scale+'px';image.style.height=h*scale+'px';image.style.transform=`translate(-50%,-50%) translate(${panX}px,${panY}px) rotate(${angle}deg)`;
  viewport.style.touchAction=zoom>1?'none':'auto';viewport.dataset.zoom=String(zoom);
  status.value=issue||`View ${angle}° · ${zoom===1?'Fit entire image':`Display zoom ${Math.round(zoom*100)}% · cropped view`}`;viewport.dataset.rotation=String(angle);
  const state={angle,zoom,panX,panY},serialized=JSON.stringify(state);if(lastState!==serialized){lastState=serialized;onChange(state);}
 }
 function button(text,label,change){const b=document.createElement('button');b.type='button';b.textContent=text;b.setAttribute('aria-label',label);b.onclick=()=>{issue='';change();paint();};tools.append(b);return b;}
 button('↶ 90°','Rotate view counterclockwise 90 degrees',()=>{angle=(angle+270)%360;});
 button('↷ 90°','Rotate view clockwise 90 degrees',()=>{angle=(angle+90)%360;});
 const fit=()=>{zoom=1;panX=panY=0;};
 button('−','Zoom out',()=>{zoom=Math.max(1,zoom/1.5);});button('+','Zoom in',()=>{zoom=Math.min(8,zoom*1.5);});
 button('Fit image','Fit entire image and preserve viewing orientation',fit);
 button('Reset view','Reset view to native orientation and fit entire image',()=>{angle=0;fit();});
 const fullscreen=button('Fullscreen','Fullscreen view',async()=>{
  try{if(document.fullscreenElement===shell)await document.exitFullscreen();else await shell.requestFullscreen();}
  catch{issue='Fullscreen unavailable. The image and its source are unchanged.';paint();}
 });fullscreen.hidden=!document.fullscreenEnabled;
 document.addEventListener('fullscreenchange',()=>{fullscreen.textContent=document.fullscreenElement===shell?'Exit fullscreen':'Fullscreen';fullscreen.setAttribute('aria-label',document.fullscreenElement===shell?'Exit fullscreen view':'Fullscreen view');paint();});
 viewport.addEventListener('pointerdown',event=>{if(zoom<=1||event.button!==0)return;drag={id:event.pointerId,x:event.clientX,y:event.clientY,panX,panY};viewport.setPointerCapture(event.pointerId);});
 viewport.addEventListener('pointermove',event=>{if(!drag||drag.id!==event.pointerId)return;panX=drag.panX+event.clientX-drag.x;panY=drag.panY+event.clientY-drag.y;paint();});
 for(const type of ['pointerup','pointercancel','lostpointercapture'])viewport.addEventListener(type,()=>{drag=null;});
 viewport.addEventListener('keydown',event=>{let handled=true;if(event.key==='+')zoom=Math.min(8,zoom*1.5);else if(event.key==='-')zoom=Math.max(1,zoom/1.5);else if(event.key==='Home')fit();else if(zoom>1&&['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)){panX+=event.key==='ArrowLeft'?40:event.key==='ArrowRight'?-40:0;panY+=event.key==='ArrowUp'?40:event.key==='ArrowDown'?-40:0;}else handled=false;if(handled){event.preventDefault();issue='';paint();}});
 tools.append(status);
 image.addEventListener('load',paint);new MutationObserver(paint).observe(image,{attributes:true,attributeFilter:['hidden','src','alt']});new ResizeObserver(paint).observe(viewport);
 const metadata=new MutationObserver(()=>{if(document.fullscreenElement===shell)paint();});for(const node of contextNodes)metadata.observe(node,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden']});paint();
 return {getState:()=>({angle,zoom,panX,panY})};
}

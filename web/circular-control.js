// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Input presentation only. Consumers must explicitly gate any command dispatch. */
export function circularControl(pad,{deadZone=.1,live=false}={}){
 if(!Number.isFinite(deadZone)||deadZone<0||deadZone>=.5)throw new RangeError('Joystick dead zone must be between zero and 0.5');
 pad.classList.add('cosmic-pad');pad.setAttribute('aria-label',live?'Steering controls':'Bounded Alt/Az step ring');
 const angles={N:-90,NE:-45,E:0,SE:45,S:90,SW:135,W:180,NW:225};
 for(const b of pad.querySelectorAll('[data-direction]')){
  const a=angles[b.dataset.direction],points=[];
  for(let t=a-20;t<=a+20;t+=4)points.push([50+49*Math.cos(t*Math.PI/180),50+49*Math.sin(t*Math.PI/180)]);
  for(let t=a+20;t>=a-20;t-=4)points.push([50+34*Math.cos(t*Math.PI/180),50+34*Math.sin(t*Math.PI/180)]);
  b.style.clipPath='polygon('+points.map(p=>p.join('% ')+'%').join(',')+')';
  const label=document.createElement('span');label.textContent=b.textContent;b.replaceChildren(label);
  label.style.left=(50+42*Math.cos(a*Math.PI/180))+'%';label.style.top=(50+42*Math.sin(a*Math.PI/180))+'%';
 }
 const stop=pad.querySelector('[data-remote-command=stop]');if(stop){stop.classList.add('cosmic-stop');pad.after(stop);}
 const stick=document.createElement('div');stick.className='cosmic-stick';stick.tabIndex=0;stick.setAttribute('role','group');stick.setAttribute('aria-label',live?'Steering joystick. Hold an arrow key or drag the handle. Release to stop.':'Analogue joystick demonstration. Live motor control unavailable. Arrow keys move the handle; release to centre.');
 const knob=document.createElement('span');knob.className='cosmic-knob';knob.setAttribute('aria-hidden','true');stick.append(knob);pad.append(stick);
 const note=document.createElement('output');note.className='joystick-note';note.textContent='JOYSTICK · LIVE CONTROL UNQUALIFIED';if(!live)pad.after(note);
 let enabled=!live,pointer=null,x=0,y=0,keyActive=false;
 const arrows=['→','↘','↓','↙','←','↖','↑','↗'];
 function geometry(){
  const r=stick.getBoundingClientRect();
  return {x:r.left+r.width/2,y:r.top+r.height/2,radius:Math.max(1,(Math.min(r.width,r.height)-knob.offsetWidth)/2-2)};
 }
 function show(nx,ny){
  const d=Math.hypot(nx,ny),clamped=Math.min(d,1),g=geometry();
  x=d>1?nx/d:nx;y=d>1?ny/d:ny;
  const strength=Math.max(0,(clamped-deadZone)/(1-deadZone));
  stick.style.setProperty('--stick-x',x*g.radius+'px');stick.style.setProperty('--stick-y',y*g.radius+'px');
  stick.style.setProperty('--intent-angle',Math.atan2(y,x)+'rad');
  stick.style.setProperty('--intent-travel',clamped*g.radius+'px');
  stick.dataset.strength=strength.toFixed(3);stick.dataset.intentX=(clamped?x/clamped*strength:0).toFixed(3);stick.dataset.intentY=(clamped?y/clamped*strength:0).toFixed(3);
  stick.dataset.deadZone=String(deadZone);stick.classList.toggle('deflected',clamped>0);
  const direction=arrows[(Math.round(Math.atan2(y,x)/(Math.PI/4))+8)%8];
  note.textContent=strength?`${direction} ${Math.round(strength*100)}% INTENT · NO MOTOR COMMAND`:'JOYSTICK · LIVE CONTROL UNQUALIFIED';
  stick.dispatchEvent(new CustomEvent('openseestar:joystick-intent',{bubbles:true,detail:{x:Number(stick.dataset.intentX),y:Number(stick.dataset.intentY),strength,engaged:pointer!==null||keyActive}}));
 }
 function reset(){
  // Intent reaches zero synchronously. Only the decorative knob animates;
  // a future Stop must never wait for transitionend or an animation timer.
  const id=pointer?.id;pointer=null;keyActive=false;stick.dataset.engaged='false';show(0,0);
  if(id!==undefined&&stick.hasPointerCapture(id))stick.releasePointerCapture(id);
 }
 function move(clientX,clientY){const g=geometry();show((clientX-g.x)/g.radius,(clientY-g.y)/g.radius);}
 stick.onpointerdown=e=>{
  if(!enabled||e.button!==0||pointer!==null||!e.isPrimary)return;
  e.preventDefault();e.stopPropagation();stick.focus({preventScroll:true});
  pointer={id:e.pointerId,x:e.clientX,y:e.clientY};
  try{stick.setPointerCapture(e.pointerId);}catch{reset();return;}
  stick.dataset.engaged='true';move(e.clientX,e.clientY);
 };
 stick.onpointermove=e=>{if(e.pointerId===pointer?.id){if(e.pointerType==='mouse'&&!(e.buttons&1)){reset();return;}pointer.x=e.clientX;pointer.y=e.clientY;move(e.clientX,e.clientY);}};
 for(const kind of ['pointerup','pointercancel','lostpointercapture'])stick.addEventListener(kind,e=>{if(e.pointerId===pointer?.id)reset();});
 stick.onkeydown=e=>{
  if(e.key==='Escape'){e.preventDefault();e.stopPropagation();reset();return;}
  if(!enabled||pointer!==null)return;
  const v={ArrowLeft:[-.2,0],ArrowRight:[.2,0],ArrowUp:[0,-.2],ArrowDown:[0,.2]};
  if(v[e.key]){e.preventDefault();e.stopPropagation();keyActive=true;if(live)show(...v[e.key].map(component=>component*5));else show(x+v[e.key][0],y+v[e.key][1]);}
  else if(['Home',' '].includes(e.key)){e.preventDefault();reset();}
 };
 stick.onkeyup=e=>{if(pointer===null&&e.key.startsWith('Arrow'))reset();};
 // Keyboard focus changes must not cancel a captured pointer still being held.
 stick.onblur=()=>{if(pointer===null)reset();};
 const hidden=()=>{if(document.hidden)reset();};document.addEventListener('visibilitychange',hidden);window.addEventListener('blur',reset);
 new ResizeObserver(()=>{if(pointer)move(pointer.x,pointer.y);else show(x,y);}).observe(stick);
 if(live){stick.setAttribute('aria-disabled','true');stick.tabIndex=-1;}
 show(0,0);
 return {reset,setEnabled(value){if(value===enabled)return;enabled=value;stick.setAttribute('aria-disabled',String(!enabled));stick.tabIndex=enabled?0:-1;if(!enabled)reset();},setDeadZone(value){if(!Number.isFinite(value)||value<0||value>=.5)throw new RangeError('Invalid joystick dead zone');deadZone=value;show(x,y);}};
}

// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {basis, dot, lift, project, radians, sky} from '/framing-geometry.js';

export const fieldCorners=(frame,[x,y])=>[[-x,-y],[x,-y],[x,y],[-x,y]].map(p=>lift(frame,...p));

export function inclusion(object, frame, half, corners=fieldCorners(frame,half)){
  const centre=project(frame,object.ray);
  const inside=centre&&centre.every((p,i)=>Math.abs(p)<=half[i]);
  if(!object.ellipse)return inside?'Centre':null;
  const {axis,x,y}=object.ellipse;
  const edges=corners.map(point=>project(axis,point));
  if(edges.some(point=>point===null))return inside?'Centre':null;
  const poly=edges.map(([u,v])=>[u/x,v/y]);
  let whole=true, intersects=inside;
  // Opposite-side rejection and boundary intersections in the axis-aligned unit disc.
  for(let i=0;i<4;i++){
    const [a,b]=poly[i], [c,d]=poly[(i+1)%4], dx=c-a,dy=d-b;
    const length=Math.hypot(dx,dy);
    if(length===0)return inside?'Centre':null;
    const distance=(dy*a-dx*b)/length;
    if(distance<1+1e-12)whole=false;
    const t=Math.max(0,Math.min(1,-(a*dx+b*dy)/(length*length)));
    if(Math.hypot(a+t*dx,b+t*dy)<=1+1e-12)intersects=true;
  }
  return whole?'Whole':intersects?'Partial':null;
}

function prepare(record){
  const ray=basis(...record.centre)[0];
  if(!record.axes)return {...record,ray};
  const [major,minor,pa]=record.axes, axis=basis(...record.centre,pa);
  const x=Math.tan(minor*radians/120),y=Math.tan(major*radians/120);
  const outline=Array.from({length:64},(_,i)=>lift(axis,x*Math.cos(i*Math.PI/32),y*Math.sin(i*Math.PI/32)));
  return {...record,ray,ellipse:{axis,x,y},outline};
}
const angle=(a,b)=>Math.acos(Math.min(1,Math.max(-1,dot(a,b))))/radians;
const fits=(region,ray,radius)=>region&&angle(region.ray,ray)+radius<=region.radius;
const svgNS='http://www.w3.org/2000/svg';

export function createObjectLayers(api,route,inspect){
  const el=id=>document.getElementById(id);
  const objects=el('nearby-outlines'), names=el('nearby-labels'), list=el('field-objects');
  let current, field, selected, chartRegion, fieldRegion, chartRequest, fieldRequest, timer;
  let mapDirty=true, inventoryDirty=true;
  const matches=new Map();

  function choose(object,control){
    selected=object;
    for(const root of [list,names])for(const button of root.querySelectorAll('button')){
      button.setAttribute('aria-pressed',String(button.dataset.object===object.id));
    }
    const info=el('canvas-object-info');
    info.textContent=[object.name,object.designation===object.name?null:object.designation,
      object.type.replaceAll('_',' '),object.centre[0].toFixed(5)+' h, '+object.centre[1].toFixed(5)+'°',
      object.ellipse?object.axes[0]+'′ × '+object.axes[1]+'′ · catalogue ellipse':
        object.size?object.size+'′ reported size · extent uncertain':'Extent uncertain',
      object.source].filter(Boolean).join(' · ');
    if(control===names){
      el('objects-detail').open=true;
      inspect();
    }
  }
  function button(object, root){
    const control=document.createElement('button');
    control.type='button';control.dataset.object=object.id;
    control.textContent=object.name;
    control.title=object.designation;
    control.setAttribute('aria-pressed',String(object.id===selected?.id));
    control.onclick=()=>choose(object,root);
    return control;
  }

  function paintMap(){
    mapDirty=false;
    const {width,height,point,reference}=current;
    const oldFocus=names.contains(document.activeElement)?document.activeElement.dataset.object:null;
    objects.replaceChildren();names.replaceChildren();
    if(!el('show-objects').checked&&!el('show-labels').checked)return;
    const entries=(chartRegion?.objects||[]).slice().sort((a,b)=>
      Number(b.id===reference)-Number(a.id===reference)||
      Number(b.id===selected?.id)-Number(a.id===selected?.id)||
      Number(b.named)-Number(a.named)||(b.size||0)-(a.size||0));
    const budget=Math.max(4,Math.min(22,Math.floor(width*height/33000)));
    let plotted=0;
    const boxes=[];
    for(const object of entries){
      const location=point(object.ray);
      if(!location)continue;
      const [x,y]=location, visible=x>=0&&y>=0&&x<width&&y<height;
      if(el('show-objects').checked && plotted<200 && object.id!==reference){
        if(visible){
          const dot=document.createElementNS(svgNS,'circle');
          dot.setAttribute('cx',x);dot.setAttribute('cy',y);dot.setAttribute('r','3');
          objects.append(dot);
          plotted++;
        }
        if(object.outline){
          const outline=object.outline.map(point);
          if(outline.every(Boolean)){
            const path=document.createElementNS(svgNS,'polygon');
            path.setAttribute('points',outline.map(p=>p.join(',')).join(' '));
            objects.append(path);
          }
        }
      }
      if(!visible||!el('show-labels').checked||boxes.length>=budget)continue;
      const control=button(object,names);
      names.append(control);
      const w=control.offsetWidth,h=control.offsetHeight;
      let placed=false;
      for(const [dx,dy] of [[9,-h-5],[-w-9,5],[9,5],[-w-9,-h-5]]){
        const l=x+dx,t=y+dy;
        if(l<4||t<30||l+w>width-4||t+h>height-25||
          boxes.some(([a,b,c,d])=>l<c+4&&l+w>a-4&&t<d+4&&t+h>b-4))continue;
        control.style.left=l+'px';control.style.top=t+'px';
        boxes.push([l,t,l+w,t+h]);
        placed=true;
        break;
      }
      if(!placed)control.remove();
    }
    if(oldFocus)[...names.children].find(btn=>btn.dataset.object===oldFocus)?.focus({preventScroll:true});
  }

  function paintInventory(){
    inventoryDirty=false;
    const region=inventoryRegion();
    const oldFocus=list.contains(document.activeElement)?document.activeElement.dataset.object:null;
    const next=new Map();
    if(region){
      const corners=fieldCorners(field.frame,field.half);
      for(const obj of region.objects){
        const relation=inclusion(obj,field.frame,field.half,corners);
        if(relation)next.set(obj.id,[obj,relation]);
      }
    }
    el('objects-count').textContent=region?(next.size+(region.limited?' shown':'')):'Checking…';
    el('objects-note').textContent=region?
      'Whole and partial use catalogue ellipses. Centre means the extent is uncertain.':
      'Checking catalogue coverage around the intended field.';
    if(matches.size===next.size&&[...next].every(([id,[,relation]])=>matches.get(id)===relation))return;
    list.replaceChildren();matches.clear();
    for(const [id,[obj,relation]] of [...next].sort((a,b)=>
      Number(b[1][0].named)-Number(a[1][0].named)||a[1][0].name.localeCompare(b[1][0].name))){
      matches.set(id,relation);
      const control=button(obj,list), badge=document.createElement('span');
      badge.textContent=relation;control.append(badge);list.append(control);
    }
    if(oldFocus)[...list.children].find(btn=>btn.dataset.object===oldFocus)?.focus({preventScroll:true});
  }
  function inventoryRegion(){
    return [chartRegion,fieldRegion].find(region=>fits(region,field.frame[0],field.radius)&&!region.limited)||
      [fieldRegion,chartRegion].find(region=>fits(region,field.frame[0],field.radius));
  }
  async function fetchRegion(slot,ray,radius){
    const signal=slot.controller.signal;
    const response=await api(route+'/objects?'+new URLSearchParams({...sky(ray),radius}),
      {signal:AbortSignal.any([signal,AbortSignal.timeout(9000)])});
    return {ray,radius,limited:response.limited,objects:response.objects.map(prepare)};
  }
  function request(){
    clearTimeout(timer);
    timer=setTimeout(()=>{
      if(!fits(chartRegion,current.ray,current.radius)&&!fits(chartRequest,current.ray,current.radius)){
        chartRequest?.controller.abort();
        const slot=chartRequest={ray:current.ray,radius:Math.min(74,current.radius*1.2+.4),controller:new AbortController()};
        fetchRegion(slot,slot.ray,slot.radius).then(region=>{
          if(chartRequest!==slot)return;
          chartRegion=region;mapDirty=inventoryDirty=true;render();
          if(!inventoryRegion())request();
        }).catch(()=>{}).finally(()=>{if(chartRequest===slot)chartRequest=null;});
      }
      if(!inventoryRegion()&&!fits(chartRequest,field.frame[0],field.radius)&&
          !fits(fieldRequest,field.frame[0],field.radius)){
        fieldRequest?.controller.abort();
        const slot=fieldRequest={ray:field.frame[0],radius:field.radius+.55,controller:new AbortController()};
        fetchRegion(slot,slot.ray,slot.radius).then(region=>{
          if(fieldRequest!==slot)return;
          fieldRegion=region;inventoryDirty=true;render();
        }).catch(()=>{
          if(fieldRequest===slot)el('objects-note').textContent='The local object list is temporarily unavailable.';
        }).finally(()=>{if(fieldRequest===slot)fieldRequest=null;});
      }
    },130);
  }
  function render(){
    if(mapDirty)paintMap();
    if(inventoryDirty)paintInventory();
  }
  for(const id of ['show-objects','show-labels']){
    el(id).onchange=()=>{mapDirty=true;if(current)render();};
  }
  return function update(state,frame,half){
    if(!current||state.view!==current.view||state.width!==current.width||state.height!==current.height||
      state.factor!==current.factor){
      mapDirty=true;current=state;
    }
    if(!field||state.draft!==field.draft){
      field={frame,half,radius:Math.atan(Math.hypot(...half))/radians,draft:state.draft};
      inventoryDirty=true;
    }
    if(mapDirty||inventoryDirty){
      render();
      if(!fits(chartRegion,current.ray,current.radius)||!inventoryRegion())request();
    }
  };
}

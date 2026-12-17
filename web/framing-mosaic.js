// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {basis,lift,project,radians} from '/framing-geometry.js';

const $=id=>document.getElementById(id);
const ns='http://www.w3.org/2000/svg';
export const defaultRegion=()=>({width_deg:3.8,height_deg:5.8,overlap:.2});
export const regionKeys=['width_deg','height_deg','overlap'];
export const dimensions=region=>[region.width_deg,region.height_deg].map(degrees=>Math.tan(degrees*radians/2));
export const requestRegion=layout=>layout?Object.fromEntries(regionKeys.map(key=>[key,layout[key]])):null;
export const sameRegion=(a,b)=>!a&&!b||!!a&&!!b&&regionKeys.every(key=>a[key]===b[key]);
export const sameGeometry=(a,b)=>['ra_hours','dec_degrees','pa_deg'].every(key=>a[key]===b[key])&&sameRegion(a.mosaic,b.mosaic);

const grips=[[-1,-1],[0,-1],[1,-1],[-1,0],[1,0],[-1,1],[0,1],[1,1]];
const corners=[[-1,-1],[1,-1],[1,1],[-1,1]];
const outline=(axes,[w,h],point)=>corners.map(([x,y])=>point(lift(axes,x*w,y*h)));
function shape(name,attrs={}){
  const node=document.createElementNS(ns,name);
  for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);
  return node;
}

export function resizeRegion(original,cursor,lock){
  const position=project(original.axes,cursor);
  if(!position)return null;
  const signs=grips[original.handle], from=dimensions(original.before.mosaic);
  const half=from.map((value,i)=>Math.max(Math.tan(.05*radians),value+
    signs[i]*(position[i]-original.grab[i])));
  if(lock){
    const ratios=half.map((value,i)=>value/from[i]);
    const axis=signs[0]&&(!signs[1]||Math.abs(ratios[0]-1)>Math.abs(ratios[1]-1))?0:1;
    for(let i=0;i<2;i++)half[i]=from[i]*ratios[axis];
  }
  if(Math.hypot(...half)>Math.tan(15*radians)||half.some(value=>value<Math.tan(.05*radians)))return null;
  return {...original.before,mosaic:{...original.before.mosaic,
    width_deg:2*Math.atan(half[0])/radians,height_deg:2*Math.atan(half[1])/radians}};
}

export function mosaicLayer(api,route,redraw,reframe){
  const inputs=Object.fromEntries(regionKeys.map(key=>[key,$('mosaic-'+key)]));
  const handles=grips.map((_,i)=>shape('circle',{r:7,'data-resize':i,'aria-hidden':'true'}));
  $('mosaic-handles').append(...handles);
  let candidate, layout, lastDraw, controller, timer, selected=1, problem, waiting=false, latest;
  let aspect=false;
  function choose(number){
    selected=number;
    lastDraw=null;
    updateDetails();
    redraw();
  }
  $('mosaic-panel-select').onchange=event=>choose(Number(event.target.value));
  $('mosaic-aspect').onchange=event=>{aspect=event.target.checked;};
  function updateDetails(){
    const picker=$('mosaic-panel-select');
    const panels=layout?.panels||[];
    if(panels.length&&!panels.some(panel=>panel.number===selected))selected=panels[0]?.number??1;
    if(picker.options.length!==panels.length){
      picker.replaceChildren(...panels.map(panel=>new Option('Panel '+panel.number,panel.number)));
    }
    picker.disabled=!panels.length;picker.value=panels.length?selected:'';
    const panel=panels.find(item=>item.number===selected);
    $('mosaic-panel-facts').textContent=panel?
      panel.centre.ra_hours.toFixed(5)+' h · '+panel.centre.dec_degrees.toFixed(5)+'° · '+panel.pa_deg.toFixed(2)+'° PA':'';
    $('mosaic-summary').textContent=problem||(waiting?'Calculating panel layout…':layout?
      layout.panels.length+(layout.panels.length===1?' panel · ':' panels · ')+layout.columns+' × '+layout.rows+' · Full ideal coverage':'');
    $('mosaic-summary').toggleAttribute('data-error',!!problem);
    const percent=value=>value===null?'—':(value*100).toFixed(1)+'%';
    $('mosaic-seams').textContent=layout?
      'Strip overlap · across '+percent(layout.overlap_axes[0])+' · down '+percent(layout.overlap_axes[1]):'';
  }

  function draftChanged(draft,saved,previewOnly){
    if(!draft.mosaic){
      clearTimeout(timer); controller?.abort();controller=null;
      candidate=layout=null;problem='';waiting=false;lastDraw=null;
      return;
    }
    const pinned=saved?.mosaic&&sameGeometry({
      ...saved.centre,pa_deg:saved.pa_deg,mosaic:requestRegion(saved.mosaic),
    },draft)?saved.mosaic:null;
    if(candidate&&sameGeometry(candidate,draft)&&(!waiting||previewOnly||controller)&&
       (!pinned||layout===pinned))return;
    candidate=draft;
    clearTimeout(timer);controller?.abort();controller=null;
    lastDraw=null;problem='';
    if(pinned){
      layout=pinned;waiting=false;updateDetails();return;
    }
    // Drop stale panel footprints while the requested region moves.
    layout=null;waiting=true;updateDetails();
    if(previewOnly)return;
    const request=controller=new AbortController();
    const params=new URLSearchParams({ra_hours:draft.ra_hours,dec_degrees:draft.dec_degrees,pa_deg:draft.pa_deg,...draft.mosaic});
    if(saved)params.set('base',saved.field_id);
    timer=setTimeout(async()=>{
      try{
        const next=await api(route+'/mosaic?'+params,{signal:AbortSignal.any([request.signal,AbortSignal.timeout(9000)])});
        if(controller!==request)return;
        layout=next;
      }catch(error){
        if(controller!==request)return;
        problem=error.message;
      }
      if(controller===request){waiting=false;updateDetails();redraw();}
    },125);
  }

  function render(draft,saved,view,scale,axes,detector,point,moving){
    latest=draft;
    $('mosaic-options').hidden=!draft.mosaic;
    $('mosaic-panel-legend').hidden=!draft.mosaic;
    const label=draft.mosaic?'Intended mosaic region':'Intended field';
    if($('framing-region-label').textContent!==label)$('framing-region-label').textContent=label;
    $('mosaic-handles').toggleAttribute('hidden',!draft.mosaic);
    $('mosaic-panels').toggleAttribute('hidden',!draft.mosaic);
    $('framing-mode').value=draft.mosaic?'mosaic':'single';
    if(!draft.mosaic){draftChanged(draft,saved,false);return;}
    for(const key of regionKeys){
      if(document.activeElement!==inputs[key])inputs[key].value=Number((draft.mosaic[key]*(key==='overlap'?100:1)).toFixed(8));
    }
    draftChanged(draft,saved,moving);
    const [width,height]=dimensions(draft.mosaic);
    for(const [i,[x,y]] of grips.entries()){
      const position=point(lift(axes,x*width,y*height));
      handles[i].toggleAttribute('hidden',!position);
      if(position){
        handles[i].setAttribute('cx',position[0]);handles[i].setAttribute('cy',position[1]);
      }
    }
    const state=[layout,view,scale,selected];
    if(lastDraw&&state.every((value,i)=>value===lastDraw[i]))return;
    lastDraw=state;
    const marks=[];
    for(const panel of layout?.panels||[]){
      const field=basis(panel.centre.ra_hours,panel.centre.dec_degrees,panel.pa_deg);
      const samples=outline(field,detector,point), pos=point(field[0]);
      if(!pos||!samples.every(Boolean))continue;
      marks.push(shape('polygon',{points:samples.map(x=>x.join(',')).join(' '),
        class:panel.number===selected?'mosaic-panel chosen':'mosaic-panel'}));
      const label=shape('text',{x:pos[0],y:pos[1],class:'mosaic-number','data-panel':panel.number});
      label.textContent=panel.number;
      const title=shape('title');title.textContent='Inspect panel '+panel.number;label.append(title);
      marks.push(label);
    }
    $('mosaic-panels').replaceChildren(...marks);
  }
  for(const key of regionKeys){
    inputs[key].onchange=event=>{
      const input=event.currentTarget;
      if(!input.value||!input.validity.valid){
        input.value=latest.mosaic[key]*(key==='overlap'?100:1);
        input.reportValidity();
        return;
      }
      const value=input.valueAsNumber/(key==='overlap'?100:1);
      const next={...latest.mosaic,[key]:value};
      if(aspect&&key!=='overlap'){
        const other=key==='width_deg'?'height_deg':'width_deg';
        next[other]=2*Math.atan(Math.tan(latest.mosaic[other]*radians/2)*
          Math.tan(value*radians/2)/Math.tan(latest.mosaic[key]*radians/2))/radians;
        if(next[other]<.1||next[other]>=30){
          input.value=latest.mosaic[key];
          $('mosaic-summary').textContent='That size is outside the locked aspect ratio range.';
          return;
        }
      }
      reframe({...latest,mosaic:next});
      input.value=Number((next[key]*(key==='overlap'?100:1)).toFixed(8));
    };
  }
  return {render,choose,locked:()=>aspect,setLock:value=>{aspect=value;$('mosaic-aspect').checked=value;},ready:()=>!!layout&&!waiting,selected:()=>selected};
}

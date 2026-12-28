// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-local manual measurements only. No device calls or astronomical calculations.
const STORAGE='openseestar.horizons.v1';
const $=id=>document.getElementById(id);
export function readSkylines(){
 try{
  const raw=localStorage.getItem(STORAGE);
  if(!raw)return {};
  if(raw.length>262144)throw Error();
  const records=JSON.parse(raw);
  if(!records||Array.isArray(records)||typeof records!=='object'||Object.keys(records).length>64||
     Object.values(records).some(p=>!p||p.schema_version!==1||typeof p.valid!=='boolean'||
      !Array.isArray(p.location)||p.location.length!==3||!p.location.every(Number.isFinite)||
      !Array.isArray(p.points)||p.points.length>72||
      p.points.some(x=>!x||![x.azimuth,x.altitude,x.uncertainty].every(Number.isFinite))))throw Error();
  return records;
 }catch{throw Error('Saved skyline profiles could not be read. Existing storage was preserved.');}
}
export const skylineFor=(site,records)=>site?.simulation_site?{simulation_site:site.simulation_site}:records[site?.id]||null;

export function createHorizon({getSite,onChange}){
 let records={},error='',shown='';
 try{records=readSkylines();}catch(e){error=e.message;}
 const key=()=>getSite()?.id||'';
 const profile=()=>skylineFor(getSite(),error?{}:records);
 const location=()=>{const s=getSite();return s?[s.latitude,s.longitude,s.elevation_m??0]:null;};
 function controls(){
  const s=getSite(),p=profile(),context=JSON.stringify([key(),location(),p]);
  if(s?.simulation_site){
   $('horizon-points').disabled=$('horizon-gap').disabled=$('horizon-save').disabled=$('horizon-invalidate').disabled=true;
   $('horizon-status').textContent='Holodeck skyline · conservative 5° envelope from the virtual landscape.';
   return;
  }
  $('horizon-points').disabled=$('horizon-gap').disabled=false;
  if(context!==shown){shown=context;$('horizon-points').value=(p?.points||[]).map(x=>`${x.azimuth}, ${x.altitude}, ${x.uncertainty}`).join('\n');$('horizon-gap').value=p?.maximum_gap_degrees??45;}
  $('horizon-save').disabled=!s||!!error;$('horizon-invalidate').disabled=!p||!!error;
  $('horizon-status').textContent=error||(!s?'Choose an observing site first.':!p?'Physical obstructions are unmeasured. Unknown sky is not clear.':!p.valid?'Measurements invalidated. Update them from the current observing position.':JSON.stringify(p.location)!==JSON.stringify(location())?'Site position changed: these measurements are invalid until updated.':`${p.points.length} user-entered skyline measurements saved for this site. Gaps larger than ${p.maximum_gap_degrees}° remain unknown.`);
 }
 function save(p){
  const next={...records,[key()]:p};
  if(Object.keys(next).length>64)throw Error('At most 64 site profiles can be stored.');
  const encoded=JSON.stringify(next);if(encoded.length>262144)throw Error('Skyline storage limit reached; existing measurements were preserved.');
  localStorage.setItem(STORAGE,encoded);records=next;controls();onChange();
 }
 $('horizon-save').addEventListener('click',()=>{
  if(!getSite()||error)return;
  try{
   const points=$('horizon-points').value.split('\n').filter(s=>s.trim()).map(line=>{
    const cells=line.split(',').map(v=>v.trim());if(cells.length!==3||cells.some(v=>!v))throw Error('Enter three numbers per line: azimuth, obstruction altitude, uncertainty.');
    const [azimuth,altitude,uncertainty]=cells.map(Number);
    if(![azimuth,altitude,uncertainty].every(Number.isFinite)||azimuth<0||azimuth>=360||altitude<0||altitude>90||uncertainty<0||uncertainty>20)throw Error('Use azimuth 0–<360°, altitude 0–90°, uncertainty 0–20°.');
    return {azimuth,altitude,uncertainty};
   });
   if(points.length>72||new Set(points.map(p=>p.azimuth)).size!==points.length)throw Error('Use at most 72 unique bearings.');
   const gap=Number($('horizon-gap').value);if(!Number.isFinite(gap)||gap<1||gap>90)throw Error('Interpolation gap must be 1–90°.');
   save({schema_version:1,valid:true,location:location(),maximum_gap_degrees:gap,points});
  }catch(e){$('horizon-status').textContent=e.message||'Measurements could not be saved.';}
 });
 $('horizon-invalidate').addEventListener('click',()=>{if(profile()&&!error)try{save({...profile(),valid:false});}catch{error='Invalidation could not be saved. Clearance is unknown; resolve storage before reusing measurements.';controls();onChange();}});
 window.addEventListener('storage',event=>{if(event.key===STORAGE||event.key===null){error='Skyline storage changed in another tab. Reload to use current measurements.';controls();onChange();}});
 return {profile,controls};
}

export function domePoint(az,alt){
 const r=(90-alt)/90*112,a=(az-90)*Math.PI/180;return [150+r*Math.cos(a),150+r*Math.sin(a)];
}
export function skyDome(result){
 const box=document.createElement('section');box.className='sky-dome';
 const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 300 300');svg.setAttribute('role','img');svg.setAttribute('aria-label','Hemispherical sky map: true north up, east right, zenith in centre. User skyline and calculated target trajectory; unknown regions are shaded.');
 const shape=(tag,attrs,text)=>{const e=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,String(v));if(text)e.textContent=text;svg.append(e);return e;};
 const point=domePoint;
 shape('circle',{cx:150,cy:150,r:112,class:'sky-unknown'});
 const skyline=result.obstruction?.skyline||[];
 for(let i=0;i<skyline.length-1;i++){
  const s=skyline[i],next=skyline[i+1];if(s.upper===null||next.upper===null)continue;
  // Whole wedge is measured only if both adjacent presentation bearings are known.
  shape('path',{d:`M150 150L${point(s.azimuth,s.upper)}L${point(next.azimuth,next.upper)}Z`,class:'sky-clear'});
  shape('path',{d:`M${point(s.azimuth,s.lower)}L${point(s.azimuth,0)}A112 112 0 0 1 ${point(next.azimuth,0)}L${point(next.azimuth,next.lower)}Z`,class:'sky-obstructed'});
 }
 for(const alt of [0,30,60]){shape('circle',{cx:150,cy:150,r:(90-alt)/90*112,class:'sky-grid'});shape('text',{x:154,y:150-(90-alt)/90*112+11,class:'sky-label'},`${alt}°`);}
 [['N',0],['E',90],['S',180],['W',270]].forEach(([label,az])=>{const[x,y]=point(az,-15);shape('text',{x,y:y+4,'text-anchor':'middle',class:'sky-label'},label);});
 for(const s of result.samples){if(s.altitude_degrees<0||s.azimuth_degrees===null)continue;const[x,y]=point(s.azimuth_degrees,s.altitude_degrees);shape('circle',{cx:x,cy:y,r:1.4,class:'sky-track'});}
 const marker=shape('circle',{cx:150,cy:150,r:5,class:'sky-marker'});
 const label=document.createElement('label');label.textContent='Inspect calculated trajectory time';
 const slider=document.createElement('input');slider.type='range';slider.min='0';slider.max=String(Math.max(0,result.samples.length-1));slider.value='0';slider.setAttribute('aria-label','Inspect calculated trajectory time');label.append(slider);
 const readout=document.createElement('output');readout.setAttribute('aria-live','polite');
 function paint(){const i=Number(slider.value),s=result.samples[i];if(!s)return;const visible=s.altitude_degrees>=0&&s.azimuth_degrees!==null;marker.setAttribute('visibility',visible?'visible':'hidden');if(visible){const[x,y]=point(s.azimuth_degrees,s.altitude_degrees);marker.setAttribute('cx',x);marker.setAttribute('cy',y);}const state=result.obstruction?.track_states?.[i]||'obstruction clearance unknown',reason=result.obstruction?.track_reasons?.[i];readout.title=reason?reason.replaceAll('_',' '):'';readout.textContent=`${s.local.slice(0,16).replace('T',' ')} ${s.local.slice(-6)} · Alt ${s.altitude_degrees.toFixed(1)}° · ${s.azimuth_degrees===null?'Az undefined':`Az ${s.azimuth_degrees.toFixed(1)}°`} · ${[state,reason].filter(Boolean).join(' · ').replaceAll('_',' ')}`;}
 slider.addEventListener('input',paint);paint();
 const legend=document.createElement('p');legend.className='small muted';legend.textContent=result.opportunity?.clearance==='survey'?'The path readout uses the angular survey. See Clear Horizon for measured regions and Survey intervals and reasons for time boundaries.':'Inner tint: above entered skyline + uncertainty · Outer tint: obstructed · Grey: unmeasured or uncertain. Geometry only; not darkness, weather or device safety.';
 box.append(svg,label,readout,legend);return box;
}

// Saved records only. This component never fetches telemetry or controls a device.
export function captureObservationDome(items,onOpen){
 const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e;};
 const box=node('div','observation-dome'),map=node('div','observation-map');
 const svg=skyDome({samples:[]}).querySelector('svg');svg.querySelector('.sky-marker').remove();
 svg.setAttribute('aria-label','Saved image observation hemisphere. North up, east right. Unmeasured sky is unknown; unqualified directions are not plotted.');
 map.append(svg);box.append(map);
 const unlocated=node('div','observation-unlocated'),pins=node('div','observation-pins');map.append(pins);
 const instrument=items.some(i=>i.observation?.instrument_position)&&!items.some(i=>i.observation?.orientation?.state==='qualified');
 if(instrument){const labels={N:'Az 0°',E:'90°',S:'180°',W:'270°'};for(const label of svg.querySelectorAll('text'))if(labels[label.textContent])label.textContent=labels[label.textContent];svg.setAttribute('aria-label','Recorded mount encoder positions, not geographic bearings or calibrated camera footprints. All sky clearance remains unknown.');}
 let qualified=0;
 for(const item of items){
  const o=item.observation;if(!o||o.state!=='observed'||o.classification!=='unclassified')continue;
  const direction=o.orientation||{},position=instrument?o.instrument_position:direction,alt=position?.altitude_degrees,az=position?.azimuth_degrees;
  const located=(instrument?!!o.instrument_position:direction.state==='qualified')&&Number.isFinite(alt)&&alt>=0&&alt<=90&&Number.isFinite(az)&&az>=0&&az<360;
  const button=node('button','observation-open',o.label);button.type='button';button.dataset.observationCapture=item.id;
  button.setAttribute('aria-label',`Open ${o.label}, Camera ${item.camera}, observed and unclassified, ${located?instrument?'recorded mount coordinates, geographic orientation unknown':'qualified recorded direction':'orientation unknown or outside hemisphere'}, ${item.source==='native_alpaca'?'real hardware':item.source==='synthetic_fixture'?'synthetic fixture':'source unknown'}`);
  button.onclick=()=>onOpen(item.id);
  if(located){
   const[x,y]=domePoint(az,alt);button.style.left=`${x/3}%`;button.style.top=`${y/3}%`;
   button.classList.add('observation-pin');button.textContent='◉';button.title=`${o.label} · recorded Alt ${alt}°, Az ${az}° · observed, not classified`;
   pins.append(button);qualified++;
  }
  {
   const row=node('article','observation-record'),state=node('p','small','OBSERVED · unclassified');
   const listButton=located?button.cloneNode(true):button;
   if(located){listButton.classList.remove('observation-pin');listButton.removeAttribute('style');listButton.textContent=o.label;listButton.onclick=()=>onOpen(item.id);}
   row.append(state,listButton,node('p','small muted',`Camera ${item.camera} · ${item.source==='native_alpaca'?'Real hardware':item.source==='synthetic_fixture'?'SYNTHETIC fixture':'Source unknown'} · ${instrument&&o.instrument_position?`Mount Alt ${alt.toFixed(3)}°, Az ${az.toFixed(3)}° · geographic orientation unknown`:direction.state==='qualified'?'Qualified recorded direction':'Orientation unknown'}`));
   const details=node('details'),summary=node('summary','','Observation evidence');
   details.append(summary,node('p','small',o.note||'Saved image association; no obstruction classification.'));
   if(o.reported_pointing){const p=o.reported_pointing;details.append(node('p','small',`Later/reported mount reading: Alt ${p.altitude_degrees}°, Az ${p.azimuth_degrees}° · ${p.measured_at}. ${direction.reason||'This is not a qualified image direction.'}`));}
   if(o.instrument_position)details.append(node('p','small','Capture bracket: '+o.instrument_position.bracket.before.measured_at+' → '+o.instrument_position.bracket.after.measured_at+'. Mount coordinates only; camera boresight and field of view unqualified.'));
   row.append(details);unlocated.append(row);
  }
 }
 box.prepend(node('p','small',instrument?'Recorded mount coordinates · geographic orientation and camera boresight unknown':qualified?'Qualified saved directions · not live telescope position':'Orientation unknown · no geographic image position asserted'));
 if(unlocated.childElementCount){unlocated.prepend(node('h3','',qualified?'Recorded observed positions':'Unlocated observed region'));box.append(unlocated);}
 if(!items.length)box.append(node('p','small','No saved image observations yet. All sky remains unknown.'));
 const legend=node('ul','observation-legend');
 for(const[state,description]of [['unknown','Unmeasured'],['observed','Image recorded; unclassified'],['obstructed','Requires obstruction evidence'],['clear','Requires clearance evidence']]){
  const item=node('li','observation-state-'+state);item.append(node('strong','',state.toUpperCase()),document.createTextNode(' · '+description));legend.append(item);
 }
 box.append(legend,node('p','small muted','An observed image is not a clear-sky measurement. No field boundary, obstruction classification or skyline change is inferred. Nearby position markers may overlap; use the photograph list.'));
 return box;
}

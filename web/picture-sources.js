// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// These identities point into the existing authenticated Library. They never start a worker.
const archiveId=/^[a-zA-Z0-9_-]{1,120}$/;
export function parsePictureSource(key){
 if(key==='follow'||key==null||key==='')return {kind:'follow'};
 if(typeof key!=='string'||key.length>1800)return null;
 if(/^[0-9a-f]{32}$/.test(key))return {kind:'recorded',id:key};
 const [kind,id,extra,...rest]=key.split(':');
 if(rest.length||!archiveId.test(id||'')||!['recorded','native','capture','exposure','session-exposure'].includes(kind))return null;
 if(!['exposure','session-exposure'].includes(kind))return extra===undefined?{kind,id}:null;
 try{
  const file=decodeURIComponent(extra||'');
  return /^[^/\\\u0000-\u001f]{1,255}\.(?:fit|fits|fts)$/i.test(file)&&file.length<=255?{kind,id,file}:null;
 }catch{return null;}
}
export const datasetPath=(id,kind)=>'/api/observe/v1/datasets/'+encodeURIComponent(id)+'/'+kind;
export const sessionPath=(id,kind)=>'/api/observe/v1/recorded/'+encodeURIComponent(id)+'/'+kind;
const fileQuery=file=>'?'+new URLSearchParams({file});
export const exposureSource=(id,file,session=false)=>(session?'session-exposure:':'exposure:')+id+':'+encodeURIComponent(file);
const capturePath=(id,kind)=>'/api/captures/v1/'+encodeURIComponent(id)+'/'+kind;
const item=(label,url)=>({label,url});
const day=stamp=>/^(\d{4}-\d{2}-\d{2})/.exec(stamp||'')?.[1];
const timing=value=>{
 if(!Number.isFinite(value)||value<=0)return null;
 const rounded=Math.round(value);
 return [rounded>=3600?Math.floor(rounded/3600)+' h':null,rounded>=60?Math.floor(rounded/60)%60+' min':null,rounded%60?rounded%60+' s':null].filter(Boolean).join(' ');
};
const named=(...values)=>values.filter(Boolean).join(' · ');

export function imageProvenance(value){
 const source=typeof value==='string'?value:value?.observation_source||value?.image_source||value?.source;
 if(['simulator','synthetic_fixture'].includes(source))
  return {label:'Simulated observation',token:'simulated'};
 if(['recorded','archived-rehearsal','archived_rehearsal','native-archive'].includes(source))
  return {label:'Archived observation / Recorded Sky',token:'archived'};
 if(['alpaca','native_alpaca','telescope'].includes(source))
  return {label:'Telescope observation',token:'telescope'};
 return {label:'Source unrecorded',token:null};
}

export function recordedPicture(row){
 const source='recorded:'+row.id;
 const name=row.dataset?.name||row.target?.name||(typeof row.dataset==='string'?row.dataset:null);
 const acquired=day(row.observed_at)||day(row.ended_at);
 const integrated=timing(row.stats?.integration_seconds);
 const provenance=imageProvenance(row);
 return {id:row.id,source:row.source||'recorded',independent_stack:['alpaca','archived-rehearsal','synthetic_fixture'].includes(row.source),archive:source,name,acquired,
  description:named(name,provenance.label,acquired,integrated),
  recorded_outcome:row.outcome,recorded_products:row.products||[],stack_revision:row.stats?.accepted,
  downloads:[...(row.products?.includes('fits')?[item(row.source==='synthetic_fixture'?'FITS — Simulated Stack':'FITS — Scientific Stack',sessionPath(row.id,'fits'))]:[]),
   ...(row.products?.includes('report')||row.ended_at?[item('Metadata',sessionPath(row.id,'report'))]:[])]};
}
export function nativePicture(row){
 const metadata=row.native_metadata||{};
 const name=row.name||null;
 const acquired=day(metadata.observed_at);
 return {id:row.id,source:'native-archive',archive:'native:'+row.id,name,acquired,
  description:named(name,'Archived observation · native telescope stack',acquired,timing(metadata.subframes*metadata.exposure_seconds)),
  display:row.native_products?.includes('preview')&&row.available!==false?datasetPath(row.id,'preview'):null,
  downloads:row.available===false?[]:[
   ...(row.native_products?.includes('fits')?[item('FITS — Scientific Stack',datasetPath(row.id,'fits'))]:[]),
   ...(row.native_products?.includes('preview')?[item('Original native JPEG',datasetPath(row.id,'preview'))]:[])],
  metadata:{...metadata,source:'Archived observation · native telescope stack',dataset:row.id,name}};
}
export function exposurePicture(row,file,session=false){
 const path=session?sessionPath:datasetPath;
 const archive=exposureSource(row.id,file,session);
 const name=row.name||null, observation_source=session?row.source:'native-archive';
 const provenance=imageProvenance(observation_source);
 return {id:archive,archive,source:'exposure-archive',observation_source,name,filename:file,
  description:named(name,provenance.label,file),
  display:row.available===false?null:path(row.id,'original-preview')+fileQuery(file),
  downloads:row.available===false?[]:[item('FITS — Original Exposure · '+provenance.label,path(row.id,'original')+fileQuery(file))],
  metadata:{source:provenance.label,...(session?{session:row.id}:{dataset:row.id}),name,filename:file}};
}
export function capturePicture(row){
 const name=named(row.source==='synthetic_fixture'?'Simulator':null,row.target?.name||row.camera_name||'Saved camera capture');
 const acquired=day(row.captured_at||row.received_at);
 return {id:row.id,archive:'capture:'+row.id,source:'capture-archive',observation_source:row.source,name,acquired,
  description:named(name,imageProvenance(row).label,acquired,timing(row.actual_exposure_seconds)),
  display:row.preview_available!==false?capturePath(row.id,'preview'):null,
  downloads:[item('FITS — Original Exposure · '+imageProvenance(row).label,capturePath(row.id,'fits')),item('Original raster',capturePath(row.id,'original')),
   item('Metadata',capturePath(row.id,'metadata'))]};
}
export function activePicture(state,fixed=false){
 if(!state?.id)return state;
 const name=state.observing_target?.name||state.recorded_name
    ||(typeof state.recorded_dataset==='object'?state.recorded_dataset?.name:null)
    ||state.recorded_datasets?.find(row=>row.id===state.recorded_dataset)?.name||null;
 if(state.source!=='recorded'&&!state.independent_stack)return {...state,name};
 return {...state,name,archive:fixed?'recorded:'+state.id:null,
  downloads:state.recorded_outcome?[
   ...(state.recorded_products?.includes('fits')?[item(state.source==='simulator'?'FITS — Simulated Stack':'FITS — Scientific Stack',sessionPath(state.id,'fits'))]:[]),
   item('Metadata',sessionPath(state.id,'report'))]:[]};
}
export function boundPicture(key,library,captures,active){
 const binding=parsePictureSource(key);
 if(!binding)return null;
 const {kind,id,file}=binding;
 if(kind==='follow')return activePicture(active);
 if(kind==='recorded'){
  if(active?.id===id&&(active.source==='recorded'||active.independent_stack))return activePicture(active,true);
  const row=library?.recorded_history?.find(entry=>entry.id===id);
  return row?recordedPicture(row):null;
 }
 if(kind==='capture'){
  const row=captures?.find(entry=>entry.id===id&&entry.state==='available');
  return row?capturePicture(row):null;
 }
 if(kind==='session-exposure'){
  const row=library?.recorded_history?.find(entry=>entry.id===id&&['alpaca','synthetic_fixture'].includes(entry.source)&&entry.has_originals);
  return row?exposurePicture({id,name:row.dataset?.name,source:row.source},file,true):null;
 }
 const row=library?.recorded_datasets?.find(entry=>entry.id===id);
 return row?(kind==='native'?nativePicture(row):exposurePicture(row,file)):null;
}

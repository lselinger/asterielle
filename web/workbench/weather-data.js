// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {hasSiteZone} from '/observing-time.js';
/* Presentation adapter for Environment.weather() responses. No IO or device code. */
const FIELDS={temperature_2m:['°C',-100,70],cloud_cover:['%',0,100],wind_speed_10m:['km/h',0,500],wind_gusts_10m:['km/h',0,500],relative_humidity_2m:['%',0,100],dew_point_2m:['°C',-100,70],surface_pressure:['hPa',300,1200]};
const numeric=(v,min,max)=>typeof v==='number'&&Number.isFinite(v)&&v>=min&&v<=max;
const date=v=>typeof v==='string'&&v.length<45&&Number.isFinite(Date.parse(v))?v:null;
export function weatherModel(input,{demo=false,site='Observatory',zone='UTC',now=Date.now()}={}){
 const raw=input?.weather??input;if(!raw||typeof raw!=='object'||!['available','stale','checking','unavailable'].includes(raw.state))throw Error('Choose an Asterielle weather response JSON file.');
 if(!hasSiteZone(zone)){throw Error('Snapshot time zone is invalid.');}
 const at=date(raw.forecast_at),age=at?(now-Date.parse(at))/1000:null;
 const stale=raw.state==='stale'||!demo&&raw.state==='available'&&(age===null||age>=3600||age< -900)||Object.values(raw.values||{}).some(p=>p?.availability==='stale');
 const values={};for(const [key,[unit,lo,hi]] of Object.entries(FIELDS)){
  const p=raw.values?.[key];if(!['checking','unavailable'].includes(raw.state)&&p&&['available','stale'].includes(p.availability)&&p.unit===unit&&numeric(p.value,lo,hi))values[key]={value:p.value,unit,stale:stale||p.availability==='stale'};
 }
 const hours=[];let previous=-Infinity;
 for(const h of (!['checking','unavailable'].includes(raw.state)&&Array.isArray(raw.series)?raw.series:[]).slice(0,12)){
  const stamp=date(h?.at),ms=Date.parse(stamp);if(!stamp||ms<=previous||at&&Math.abs(ms-Date.parse(at))>=86400000)continue;
  const row={at:stamp};for(const [key,[,lo,hi]]of Object.entries({...FIELDS,precipitation_probability:['%',0,100]})){
   const field=key==='temperature_2m'?'temperature':key;if(numeric(h[field],lo,hi))row[field]=h[field];
  }
  hours.push(row);previous=ms;
 }
 return {providerUnavailable:raw.provider_unavailable===true,state:stale?'stale':raw.state,values,hours,at,receivedAt:date(raw.received_at),demo,site:String(site).slice(0,80),zone,source:typeof raw.source==='string'?raw.source.slice(0,96):'Source unspecified',licence:typeof raw.licence==='string'?raw.licence.slice(0,64):'Licence unspecified'};
}
export function demoWeather(kind='night',site=null,simulation=null){
 const current={temperature_2m:-6.2,cloud_cover:27,wind_speed_10m:9,wind_gusts_10m:14,relative_humidity_2m:68,dew_point_2m:-11.2,surface_pressure:1018};
 if(site?.timezone==='America/Vancouver')Object.assign(current,{temperature_2m:7.3,cloud_cover:70,relative_humidity_2m:86,dew_point_2m:5.1,surface_pressure:1004});
 if(site?.timezone==='America/Santiago')Object.assign(current,{temperature_2m:13.1,cloud_cover:8,relative_humidity_2m:24,dew_point_2m:-6.8,surface_pressure:826});
 if(simulation&&Number.isFinite(simulation.cloud_cover))current.cloud_cover=simulation.cloud_cover;
 if(Number.isFinite(simulation?.ambient_temperature_c)){
  current.temperature_2m=simulation.ambient_temperature_c;
  current.dew_point_2m=current.temperature_2m-(100-current.relative_humidity_2m)/5;
 }
 const at=simulation?.simulated_at||'2026-11-19T03:00:00Z';
 const values=Object.fromEntries(Object.entries(current).map(([key,value])=>[key,{value,unit:FIELDS[key][0],availability:'available'}]));
 const clouds=[0,-3,-9,-11,-7,8,20,11,3,-3,-5,-9].map(delta=>Math.max(0,Math.min(100,current.cloud_cover+delta)));
 const raw={state:'available',source:simulation?'Holodeck modelled weather':'Synthetic Open-Meteo-shaped fixture',licence:'Demonstration data',forecast_at:at,received_at:at,values,series:clouds.map((cloud_cover,i)=>({at:new Date(Date.parse(at)+i*3600000).toISOString(),cloud_cover,temperature:current.temperature_2m-i*.5,wind_speed_10m:9+i%4,wind_gusts_10m:14+i%4,relative_humidity_2m:Math.min(100,current.relative_humidity_2m+i),dew_point_2m:current.dew_point_2m-i*.3,precipitation_probability:i<5?5:15}))};
 if(kind==='missing'){delete values.relative_humidity_2m;delete values.dew_point_2m;delete raw.series[3].cloud_cover;delete raw.series[6].temperature;}
 if(kind==='loading'){raw.state='checking';raw.values={};raw.series=[];}
 if(kind==='unavailable'){raw.state='unavailable';raw.values={};raw.series=[];raw.forecast_at=null;raw.received_at=null;}
 if(kind==='offline'){raw.state='stale';for(const p of Object.values(values))p.availability='stale';}
 return weatherModel(raw,{demo:true,site:(site?.name||'Prairie observatory')+' · Simulator',zone:site?.timezone||'America/Regina'});
}

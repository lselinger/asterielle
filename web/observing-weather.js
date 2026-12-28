// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
/* Forecast presentation only; optional values remain absent, never zero-filled. */
const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
export function observingWeather(host,weather,zone,{compact=false,showHours=true}={}){
 const values=weather.values||{};
 const fields=[['cloud_cover','Cloud cover',0],['temperature_2m','Outdoor temperature',1],['wind_speed_10m','Wind · 10 m',0],['wind_gusts_10m','Gusts · 10 m',0],['relative_humidity_2m','Humidity',0],['dew_point_2m','Dew point',1],['precipitation','Modelled precipitation',1]];
 const cloud=values.cloud_cover;
 if(cloud?.availability==='available'){
  const lead=node('div');lead.className='weather-clear';lead.append(node('strong',`${(100-cloud.value).toFixed(0)}%`),node('span','Clear-sky fraction · 100% − cloud cover'),node('small','Forecast estimate, not transparency or astronomical seeing.'));host.append(lead);
 }
 for(const [key,label,digits]of fields){const p=values[key];if(p?.availability!=='available')continue;const item=node('div');item.append(node('strong',`${p.value.toFixed(digits)}${p.unit}`),node('small',label));host.append(item);}
 const hours=(weather.series||[]).slice(0,12);if(!showHours||!hours.length)return;
 const time=at=>siteClock(zone, {hour:'2-digit',minute:'2-digit'}).format(new Date(at));
 const wrap=node('div');wrap.className='weather-hourly';wrap.append(node('h4','Next hours · cloud-cover forecast'),node('p',`Times in ${zone}. Missing values are left blank; all values are model forecasts.`));
 if(hours.some(h=>Number.isFinite(h.cloud_cover))){
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 600 165');svg.setAttribute('role','img');svg.setAttribute('aria-label',`Hourly cloud-cover forecast, 0 to 100 percent, times in ${zone}; exact values in the forecast table`);
  function shape(tag,attrs,text){const e=document.createElementNS(ns,tag);for(const [k,v]of Object.entries(attrs))e.setAttribute(k,v);if(text)e.textContent=text;svg.append(e);return e;}
  for(const value of [0,50,100]){const y=125-value;shape('line',{x1:40,x2:590,y1:y,y2:y,class:'weather-grid'});shape('text',{x:34,y:y+4,'text-anchor':'end'},`${value}%`);}
  const step=540/hours.length;
  hours.forEach((hour,index)=>{if(!Number.isFinite(hour.cloud_cover))return;const bar=shape('rect',{x:42+index*step,y:125-hour.cloud_cover,width:Math.max(2,step-6),height:hour.cloud_cover,class:'weather-cloud-bar'});const title=document.createElementNS(ns,'title');title.textContent=`${time(hour.at)}: ${hour.cloud_cover}% cloud cover`;bar.append(title);});
  for(const i of [...new Set([0,Math.floor(hours.length/2),hours.length-1])])shape('text',{x:44+i*step,y:150},time(hours[i].at));wrap.append(svg);
 }
 const columns=[['cloud_cover','Cloud %'],['precipitation_probability','Precipitation probability %'],['wind_speed_10m','Wind km/h'],['wind_gusts_10m','Gust km/h'],['relative_humidity_2m','Humidity %'],['dew_point_2m','Dew point °C'],['temperature','Temperature °C']].filter(([key])=>hours.some(h=>Number.isFinite(h[key])));
 const detail=node('details'),summary=node('summary','Hourly values & forecast context'),scroll=node('div');scroll.className='weather-table-scroll';scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label','Hourly forecast values; scroll horizontally for additional fields');
 const table=node('table'),caption=node('caption',`Model forecasts · ${zone}`),head=node('thead'),row=node('tr'),body=node('tbody');
 for(const label of ['Time',...columns.map(c=>c[1])]){const th=node('th',label);th.scope='col';row.append(th);}head.append(row);
 for(const hour of hours){const tr=node('tr'),th=node('th',time(hour.at));th.scope='row';tr.append(th);for(const [key]of columns)tr.append(node('td',Number.isFinite(hour[key])?String(hour[key]):'Unavailable'));body.append(tr);}table.append(caption,head,body);scroll.append(table);detail.append(summary,scroll);wrap.append(detail);if(compact){const forecast=node('details'),summary=node('summary','Hourly cloud forecast & conditions');forecast.className='weather-forecast-disclosure';forecast.append(summary,wrap);host.append(forecast);}else host.append(wrap);
}

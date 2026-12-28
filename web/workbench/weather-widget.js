// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
/* Weather presentation only. Accepts a normalized model; never retrieves data. */
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
const ns='http://www.w3.org/2000/svg';
function svg(tag,attrs){const n=document.createElementNS(ns,tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,v);return n;}
function cloudArt(){
 const art=svg('svg',{viewBox:'0 0 300 180',class:'wx-art','aria-hidden':'true',focusable:'false'});
 const defs=svg('defs',{}),gradient=svg('linearGradient',{id:'wx-cloud-light',x1:'0',y1:'0',x2:'.3',y2:'1'});gradient.append(svg('stop',{offset:'0',class:'wx-light-top'}),svg('stop',{offset:'1',class:'wx-light-bottom'}));defs.append(gradient);art.append(defs);
 // Original vector atmosphere. No photographic or observational claim, no moon-phase inference.
 for(const [x,y,r]of [[45,28,1],[211,25,1.4],[260,72,1],[111,18,.8],[179,54,.8],[72,65,1]])art.append(svg('circle',{cx:x,cy:y,r,class:'wx-star'}));
 art.append(svg('ellipse',{cx:160,cy:139,rx:106,ry:15,class:'wx-cloud-shadow'}));
 const path='M69 126C36 126 35 85 63 80C59 46 108 35 123 64C150 35 194 54 194 80C237 70 257 126 216 132L78 132Z';
 art.append(svg('path',{d:path,class:'wx-cloud-back'}),svg('path',{d:'M93 144C62 144 62 108 88 102C85 75 121 67 138 89C161 67 193 80 196 104C226 101 241 144 211 149H99Z',class:'wx-cloud-front'}));return art;
}
function icon(kind){const n=svg('svg',{viewBox:'0 0 24 24','aria-hidden':'true',class:'wx-small-icon'});const paths={cloud:'M5 17a4 4 0 0 1-1-8 6 6 0 0 1 11-2 5 5 0 1 1 3 10Z',wind:'M3 8h13a3 3 0 1 0-3-3M3 12h17M3 16h10a3 3 0 1 1-3 3',water:'M12 3S5 11 5 15a7 7 0 0 0 14 0c0-4-7-12-7-12Z',temperature:'M10 14V5a2 2 0 0 1 4 0v9a5 5 0 1 1-4 0M12 9v9'};n.append(svg('path',{d:paths[kind]||paths.cloud}));return n;}
const value=(m,key,digits=0)=>{const p=m.values[key];return p?`${p.value.toFixed(digits)}${p.unit}`:'—';};
export function weatherWidget(host,model,view={hour:0,details:false},onChange=()=>{}){
 const previousHours=host.querySelector('.wx-hours');if(previousHours)view.hourScroll=previousHours.scrollLeft;
 host.replaceChildren();host.classList.add('wx-widget');host.dataset.state=model.state;
 const stamp=at=>at?siteClock(model.zone, {hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(at)):'Unknown';
 const shell=el('div','wx-shell'),top=el('div','wx-top'),label=el('span','wx-label',model.demo?'DEMO · NOT CURRENT WEATHER':model.live?(model.state==='unavailable'?'WEATHER UNAVAILABLE':'PROVIDER FORECAST · NOT A SENSOR'):'IMPORTED SNAPSHOT · OFFLINE');
 const freshness=el('span','wx-freshness',model.state==='stale'?'STALE':model.state==='checking'?'LOADING':model.state==='unavailable'?'UNAVAILABLE':'MODEL FORECAST');top.append(label,freshness);
 const place=el('h3','wx-site',model.site);shell.append(top,place);
 if(model.state==='stale'&&model.receivedAt){
  const age=Math.max(0,Math.floor((Date.now()-Date.parse(model.receivedAt))/60000));
  shell.append(el('p','wx-condition',(model.providerUnavailable?'Provider temporarily unavailable · ':'')+'Last successful forecast · '+age+' min ago'));
 }
 if(['checking','unavailable'].includes(model.state)){
  const empty=el('div','wx-empty');empty.append(cloudArt(),el('h4','',model.state==='checking'?'Requesting forecast':'Forecast unavailable'),el('p','',model.state==='checking'?'No forecast has arrived yet.':(model.source==='Open-Meteo'||model.source==='Forecast request failed'?'Provider temporarily unavailable. Try again in Weather source & site sharing.':model.source+'.')));
  if(model.state==='checking')empty.setAttribute('aria-busy','true');shell.append(empty);
 }else{
  const hero=el('div','wx-hero'),reading=el('div','wx-reading'),temp=model.values.temperature_2m;
  reading.append(el('span','wx-overline',model.state==='stale'?'LAST MODEL ESTIMATE':'OUTSIDE YOUR OBSERVATORY'));
  const measure=el('div','wx-temperature');measure.append(el('strong','',temp?temp.value.toFixed(1):'—'),el('span','',temp?'°C':''));measure.setAttribute('aria-label',temp?`Forecast temperature ${temp.value} degrees Celsius`:'Temperature unavailable');reading.append(measure);
  const cloud=model.values.cloud_cover;reading.append(el('p','wx-condition',cloud?`Clear sky ${(100-cloud.value).toFixed(0)}% · ${cloud.value}% cloud cover`:'Cloud cover unavailable'));hero.append(reading,cloudArt());shell.append(hero);
  const metrics=el('div','wx-metrics weather-secondary');
  for(const [key,title,kind]of [['wind_speed_10m','Wind · 10 m','wind'],['relative_humidity_2m','Humidity','water'],['cloud_cover','Clear sky','cloud'],...(view.showDewPoint?[["dew_point_2m","Dew point","temperature"]]:[])]){
   const cell=el('div','wx-metric');cell.append(icon(kind),el('span','',title),el('strong','',key==='cloud_cover'&&cloud?`${(100-cloud.value).toFixed(0)}%`:value(model,key)));metrics.append(cell);
  }shell.append(metrics);
  const cloudSummary=el('p','wx-compact-summary',`${value(model,'wind_speed_10m')} wind · ${value(model,'relative_humidity_2m')} humidity`);shell.append(cloudSummary);
  if(model.hours.length){
   const forecast=el('section','wx-forecast weather-forecast');forecast.setAttribute('aria-label','Hourly model forecast');
   const heading=el('div','wx-forecast-heading');heading.append(el('h4','',model.state==='stale'?'Saved forecast':model.demo?'Through the night':'Hours ahead'),el('span','',`Forecast · ${model.zone}`));forecast.append(heading);
   const graph=svg('svg',{viewBox:'0 0 600 104',preserveAspectRatio:'none',class:'wx-trend',role:'img','aria-label':'Cloud-cover forecast from 0 to 100 percent. Missing values have gaps. Exact values are in the hourly buttons and details.'});
   for(const v of [0,50,100]){const y=80-v*.64;graph.append(svg('line',{x1:34,x2:596,y1:y,y2:y,class:'wx-grid'}));}
   let points=[];const flush=()=>{if(points.length){graph.append(svg('polyline',{points:points.join(' '),class:'wx-line'}));points=[];}};
   model.hours.forEach((h,i)=>{if(Number.isFinite(h.cloud_cover)){const x=38+i*550/Math.max(1,model.hours.length-1),y=80-h.cloud_cover*.64;points.push(`${x},${y}`);graph.append(svg('circle',{cx:x,cy:y,r:i===view.hour?4:2,class:i===view.hour?'wx-point-selected':'wx-point'}));}else flush();});flush();const chart=el('div','wx-chart'),axis=el('div','wx-axis');axis.setAttribute('aria-hidden','true');for(const tick of ['100%','50%','0%'])axis.append(el('span','',tick));chart.append(axis,graph);forecast.append(chart);
   const hours=el('div','wx-hours');hours.setAttribute('aria-label','Select an hour to inspect');hours.onscroll=()=>{view.hourScroll=hours.scrollLeft;};
   model.hours.forEach((h,i)=>{const b=el('button','wx-hour');b.type='button';b.dataset.hour=i;b.title=h.at;b.setAttribute('aria-pressed',String(view.hour===i));b.setAttribute('aria-label',`${stamp(h.at)}: ${Number.isFinite(h.cloud_cover)?h.cloud_cover+' percent cloud cover':'cloud cover unavailable'}, ${Number.isFinite(h.temperature)?h.temperature+' degrees Celsius':'temperature unavailable'}`);
    b.append(el('span','',stamp(h.at)),icon('cloud'),el('strong','',Number.isFinite(h.temperature)?`${h.temperature.toFixed(0)}°`:'—'),el('small','',Number.isFinite(h.cloud_cover)?`${h.cloud_cover}% cloud`:'Cloud —'));
    b.onclick=()=>{view.hour=i;onChange();host.querySelector(`[data-hour="${i}"]`)?.focus({preventScroll:true});};hours.append(b);
   });forecast.append(hours);
   const h=model.hours[Math.min(view.hour,model.hours.length-1)],inspect=el('p','wx-hour-detail');inspect.setAttribute('role','status');
   inspect.textContent=`${stamp(h.at)} · ${Number.isFinite(h.precipitation_probability)?h.precipitation_probability+'% precipitation probability':'Precipitation probability unavailable'}${Number.isFinite(h.wind_gusts_10m)?' · Gusts '+h.wind_gusts_10m+' km/h':''}`;forecast.append(inspect);shell.append(forecast);
  }
 }
 const details=el('details','wx-details');details.open=view.details;const summary=el('summary','','Forecast details & source');details.append(summary);
 const fields=el('dl','wx-details-grid');for(const [label,text]of [['Gusts · 10 m',value(model,'wind_gusts_10m')],['Dew point',value(model,'dew_point_2m',1)],['Surface pressure',value(model,'surface_pressure')],['Forecast time',model.at?`${model.at} · ${stamp(model.at)} local`:'Unavailable'],['Last receipt',model.receivedAt||'Unavailable']])fields.append(el('dt','',label),el('dd','',text));
 const attribution=el('p','wx-attribution');if(!model.demo&&model.source==='Open-Meteo'){const link=el('a','','Open-Meteo');link.href='https://open-meteo.com/';link.rel='noreferrer';attribution.append(link,document.createTextNode(` · ${model.licence}`));}else attribution.textContent=`${model.source} · ${model.licence}`;
 details.append(fields,attribution,el('p','','Model forecasts, not local sensors. Clear sky = 100% − forecast cloud cover; it is not transparency, astronomical seeing or an observing score.'),el('p','','The vector atmosphere is illustrative, not an observation or a moon-phase prediction. All values remain accessible here at every widget size.'));
 if(model.hours.length){const table=el('table','wx-table'),caption=el('caption','',`Hourly forecast · ${model.zone}`),head=el('tr');for(const name of ['Time','Cloud %','Temp °C','Precip. chance %']){const th=el('th','',name);th.scope='col';head.append(th);}const thead=el('thead');thead.append(head);const body=el('tbody');for(const h of model.hours){const tr=el('tr');tr.append(el('th','',stamp(h.at)));for(const key of ['cloud_cover','temperature','precipitation_probability'])tr.append(el('td','',Number.isFinite(h[key])?h[key]:'—'));body.append(tr);}table.append(caption,thead,body);details.append(table);}
 details.ontoggle=()=>{view.details=details.open;};shell.append(details);host.append(shell);const strip=host.querySelector('.wx-hours');if(strip)strip.scrollLeft=view.hourScroll||0;
}

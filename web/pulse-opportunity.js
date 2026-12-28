// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
// Cached Weather Intelligence assessments, without fetching a remote forecast.
const SVG='http://www.w3.org/2000/svg';
const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e;};
const shape=(tag,attrs)=>{const e=document.createElementNS(SVG,tag);for(const [key,value] of Object.entries(attrs))e.setAttribute(key,value);return e;};
const labels={favourable:'Favourable',unfavourable:'Outside preferences',stale:'Forecast stale',
  unavailable:'Forecast unavailable',conflicting:'Conflicting forecast'};
const reasons={cloud:'Cloud',precipitation:'Precipitation',precipitation_probability:'Precipitation chance',
  gust:'Gusts',dew_margin:'Dew margin',missing_hour:'Missing forecast hour',conflicting_hours:'Conflicting forecast hours'};

export function opportunityGauge(){
  const element=node('section','pulse-opportunity');
  element.setAttribute('aria-label','Weather observing outlook');
  const dial=shape('svg',{viewBox:'0 0 120 72',role:'img','aria-label':'Weather suitability'});
  dial.append(shape('path',{d:'M 10 62 A 50 50 0 0 1 35 18.7',class:'opportunity-red'}),
    shape('path',{d:'M 35 18.7 A 50 50 0 0 1 85 18.7',class:'opportunity-amber'}),
    shape('path',{d:'M 85 18.7 A 50 50 0 0 1 110 62',class:'opportunity-green'}));
  const needle=shape('path',{d:'M 60 62 L 60 20',class:'opportunity-needle'}), hub=shape('circle',{cx:60,cy:62,r:3});
  dial.append(needle,hub);
  const body=node('div','opportunity-body'),top=node('div','opportunity-top');
  const heading=node('strong','','Weather outlook'),status=node('span','opportunity-status','Forecast unavailable');
  top.append(heading,status);
  const when=node('p','opportunity-time','');
  const slider=node('input');slider.type='range';slider.min='0';slider.max='0';slider.step='1';slider.value='0';
  slider.setAttribute('aria-label','Forecast look-ahead in hours');slider.disabled=true;
  const controls=node('div','opportunity-controls'),now=node('button','pulse-button','Now');
  now.type='button';controls.append(slider,now);
  const detail=node('a','opportunity-link','Weather details');detail.href='/planner?tool=weather#plan';
  const explanation=node('p','opportunity-detail','Uses cached forecasts and observing-site weather preferences.');
  body.append(top,when,controls,detail,explanation);element.append(dial,body);
  let data=null,due=0,closed=false,controller=null,offset=0;
  const clock=value=>{
    try{return siteClock(data?.timezone||undefined, {hour:'2-digit',minute:'2-digit',timeZoneName:'short'}).format(new Date(value));}
    catch{return new Date(value).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});}
  };
  function paint(){
    const current=Date.now(),slots=data?.slots||[];
    const end=Math.max(0,...slots.map(s=>Date.parse(s.end)).filter(Number.isFinite));
    const maximum=Math.max(0,Math.min(72,Math.floor((end-current)/3600000)));
    slider.max=String(maximum);slider.disabled=!maximum;
    if(offset>maximum){offset=maximum;slider.value=String(offset);}
    const selected=current+offset*3600000;
    const slot=slots.find(row=>Date.parse(row.start)<=selected&&selected<Date.parse(row.end));
    const expired=data?.expires_at&&Date.parse(data.expires_at)<=current;
    const state=expired?'stale':data?.state==='available'?(slot?.state||'unavailable'):(data?.state||'unavailable');
    status.textContent=labels[state]||'Forecast unavailable';
    element.dataset.weather=state;
    needle.toggleAttribute('hidden',!['favourable','unfavourable'].includes(state));
    needle.setAttribute('transform','rotate('+(state==='favourable'?55:-55)+' 60 62)');
    dial.setAttribute('aria-label','Weather outlook: '+status.textContent);
    when.textContent=offset?'Now '+clock(current)+' · +'+offset+' h · '+clock(selected):'Now · '+clock(current);
    slider.setAttribute('aria-valuetext',offset?'+'+offset+' hours · '+clock(selected):'Now · '+clock(current));
    now.disabled=offset===0;
    const why=(slot?.reasons||[]).map(code=>reasons[code]||code.replaceAll('_',' ')).join(' · ');
    explanation.textContent=[data?.site,data?.source,why,'Hourly model · '+(data?.configured?'saved site preferences':'default preferences')+' · physical safety unverified'].filter(Boolean).join(' · ');
  }
  slider.oninput=()=>{offset=Number(slider.value);paint();};
  now.onclick=()=>{offset=0;slider.value='0';paint();};
  async function refresh(){
    if(closed)return;
    paint();
    if(Date.now()<due||controller)return;
    due=Date.now()+15000;controller=new AbortController();
    const timeout=setTimeout(()=>controller?.abort(),5000);
    try{
      const response=await fetch('/api/pulse/v1/opportunity',{cache:'no-store',signal:controller.signal});
      if(!response.ok)throw Error();
      data=await response.json();
    }catch{
      if(data)data={...data,state:'unavailable',slots:[]};
    }finally{clearTimeout(timeout);controller=null;if(!closed)paint();}
  }
  paint();
  return {element,refresh,close(){closed=true;controller?.abort();}};
}

// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {altitudeShape as shape, altitudeX, altitudeSolarBands} from '/night-timeline.js';

export const instant = Date.parse;
export const bounds = row => [instant(row.start.utc), instant(row.end.utc)];

const dashes=['','8 4','2 4','12 3 2 3','4 3','10 3 4 3','6 3 2 3','3 3'];
const colorIndex=id=>[...id].reduce((value, character)=>(Math.imul(value,31)+character.charCodeAt(0))>>>0,0)%dashes.length;
const styleAt=index=>({color:`var(--night-curve-${index})`,dash:dashes[index]});
export const targetStyle=id=>styleAt(colorIndex(id));

export function planTargetStyles(ids) {
  const used=new Set(), styles=new Map();
  for(const id of [...new Set(ids)].sort()){
    let index=colorIndex(id);
    while(used.size<dashes.length&&used.has(index))index=(index+1)%dashes.length;
    used.add(index);styles.set(id,styleAt(index));
  }
  return id=>styles.get(id)||targetStyle(id);
}

export function coversOpportunity(row, start, end) {
  if (row?.status !== 'calculated' || !row.opportunity) return false;
  let cursor = start;
  for (const [a, b] of row.opportunity.intervals.map(bounds).sort((x, y) => x[0] - y[0])) {
    if (a <= cursor && b > cursor) cursor = b;
    if (cursor >= end) return true;
  }
  return false;
}

export function sampleAltitude(samples, time) {
  const right = samples.findIndex(sample => instant(sample.utc) >= time);
  if (right < 0 || time < instant(samples[0].utc)) return null;
  const b = samples[right];
  if (right === 0) return b.altitude_degrees;
  const a = samples[right - 1];
  const fraction = (time - instant(a.utc)) / (instant(b.utc) - instant(a.utc));
  return a.altitude_degrees + fraction * (b.altitude_degrees - a.altitude_degrees);
}

let plotSequence=0;
export const altitudeProjector = (fullRange=false) => altitude => 28+(90-altitude)*212/(fullRange?180:90);
export const altitudeTicks = fullRange => fullRange?[-90,-60,-30,0,30,60,90]:[0,15,30,45,60,75,90];

export function trajectoryPlot({start, end, timezone, solar, minimum, title, ticks=6,fullRange=false}) {
  const svg = shape('svg', {viewBox:'0 0 900 280', class:'celestial-plot',preserveAspectRatio:'none', role:'img', 'aria-label':title});
  const x = time => altitudeX(time, start, end), y = altitudeProjector(fullRange);
  const clipId='trajectory-sky-'+(++plotSequence);
  const clip=shape('clipPath',{id:clipId});
  clip.append(shape('rect',{x:58,y:28,width:820,height:212}));svg.append(clip);
  const layer=()=>shape('g',{'clip-path':`url(#${clipId})`});
  svg.append(shape('rect', {x:58,y:28,width:820,height:212,class:solar?'nt-day':'whole-unknown-plot'}));
  for (const band of altitudeSolarBands(solar,start,end)) {
    svg.append(shape('rect',{x:x(band.a),y:28,width:x(band.b)-x(band.a),height:212,class:band.cls}));
  }
  const text = (value, attrs) => {const label=shape('text',attrs);label.textContent=value;svg.append(label);};
  for (const altitude of altitudeTicks(fullRange)) {
    svg.append(shape('line',{x1:58,x2:878,y1:y(altitude),y2:y(altitude),class:altitude===0?'nt-horizon':'nt-grid'}));
    text(altitude+'°',{x:48,y:y(altitude)+4,'text-anchor':'end'});
  }
  if (Number.isFinite(minimum)) svg.append(shape('line',{x1:58,x2:878,y1:y(minimum),y2:y(minimum),class:'nt-limit'}));
  const format = new Intl.DateTimeFormat('en',{timeZone:timezone,hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  for (let i=0; i<=ticks; i++) {
    const time=start+(end-start)*i/ticks;
    svg.append(shape('line',{x1:x(time),x2:x(time),y1:28,y2:240,class:'nt-grid'}));
    text(format.format(time),{x:x(time),y:263,'text-anchor':i===0?'start':i===ticks?'end':'middle'});
  }
  const curve = (row, id, attrs={}) => {
    const style = targetStyle(id);
    return shape('polyline',{points:row.samples.map(sample=>[x(instant(sample.utc)),y(sample.altitude_degrees)].join(',')).join(' '),fill:'none',stroke:style.color,
      'stroke-dasharray':style.dash,class:'whole-altitude-curve',...attrs});
  };
  return {svg,x,y,curve,layer};
}

export function obstructionSegments(plot, row, start, end) {
  const layer = shape('g',{'aria-label':'Target-specific skyline obstruction'});
  for (const interval of row.obstruction?.intervals || []) {
    if (interval.state !== 'obstructed') continue;
    const [a,b] = bounds(interval), lo=Math.max(start,a), hi=Math.min(end,b);
    if (hi <= lo) continue;
    const times=[lo,...row.samples.map(s=>instant(s.utc)).filter(t=>t>lo&&t<hi),hi];
    const points=times.map(t=>[t,sampleAltitude(row.samples,t)]).filter(([,alt])=>alt!==null)
      .map(([t,alt])=>`${plot.x(t)},${plot.y(alt)}`).join(' ');
    const mark=shape('polyline',{points,class:'trajectory-obstruction'});
    const title=shape('title');title.textContent=`Obstructed · ${interval.start.local} → ${interval.end.local}`;mark.append(title);
    layer.append(mark);
  }
  return layer;
}

export function observingMarker(snapshot) {
  if (!snapshot || !['alpaca','simulator'].includes(snapshot.source)) return null;
  if ((snapshot.source==='simulator') !== (snapshot.operating_context?.mode==='simulator')) return null;
  const stages=snapshot.observing_sequence||{};
  if (stages.slew==='active' || stages.centre==='active' || snapshot.phase==='acquiring') {
    const target=snapshot.observing_target||snapshot.commanded_target||snapshot.target;
    return target?.id ? {target,stage:stages.slew==='active'?'Slewing':'Acquiring'} : null;
  }
  const target=snapshot.verified_field_target;
  if (snapshot.tracking===true && snapshot.mount_link==='verified' && target?.id &&
      (snapshot.source==='alpaca' || snapshot.acquired_target===target.id) && !['stopping','stowing','stopped','action_required','disconnected'].includes(snapshot.phase)) {
    return {target,stage:'Tracking confirmed'};
  }
  return null;
}

// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// FK5 J2000 ray geometry. See the Picture Perfect TAN study for derivation.
export const radians = Math.PI / 180;
export const wrap = angle => {
  const remainder = angle % 360;
  const normalized = remainder < 0 ? 360 + remainder : remainder;
  return normalized === 360 ? 0 : normalized + 0;
};
export const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
const unit = a => {
  const norm = Math.hypot(...a);
  if (!(norm > 0 && Number.isFinite(norm))) throw Error('This direction is undefined.');
  return a.map(x=>x/norm);
};
export function basis(raHours, decDegrees, paDegrees=0){
  const a=raHours*15*radians, d=decDegrees*radians, theta=paDegrees*radians;
  const centre=[Math.cos(d)*Math.cos(a),Math.cos(d)*Math.sin(a),Math.sin(d)];
  const east=[-Math.sin(a),Math.cos(a),0], north=cross(centre,east);
  const right=east.map((e,i)=>-Math.cos(theta)*e+Math.sin(theta)*north[i]);
  const up=east.map((e,i)=>Math.sin(theta)*e+Math.cos(theta)*north[i]);
  return [centre,right,up];
}
export function lift([centre,right,up], x, y){
  return unit(centre.map((c,i)=>c+x*right[i]+y*up[i]));
}
export function project([centre,right,up], ray){
  const z=dot(ray,centre);
  return z>1e-12?[dot(ray,right)/z,dot(ray,up)/z]:null;
}
export function sky([x,y,z]){
  return {ra_hours:wrap(Math.atan2(y,x)/radians)/15,
    dec_degrees:Math.atan2(z,Math.hypot(x,y))/radians};
}
export function positionAngle(frame, ray){
  const p=project(frame,ray);
  if(!p || Math.hypot(...p)<1e-10) return null;
  // In a north-up frame chart right is west.
  return wrap(Math.atan2(-p[0],p[1])/radians);
}
export function transport(frame, origin, cursor){
  const axis=cross(origin,cursor), divisor=1+dot(origin,cursor);
  if(divisor<1e-10) return null;
  return frame.map(vector=>{
    const first=cross(axis,vector),second=cross(axis,first);
    return unit(vector.map((v,i)=>v+first[i]+second[i]/divisor));
  });
}
export function readFrame(frame){
  const centre=sky(frame[0]);
  if(Math.abs(centre.dec_degrees)>=90-1e-9) return null;
  const [,west,north]=basis(centre.ra_hours,centre.dec_degrees);
  return {...centre, pa_deg:wrap(Math.atan2(-dot(frame[2],west),dot(frame[2],north))/radians)};
}
// Canvas orientation may follow a pose away from the current chart centre.
export const mirroredView=([centre,right,up])=>dot(centre,cross(right,up))>0;
export function viewingFrame(centre, anchor){
  const pos=sky(centre);
  const north=basis(pos.ra_hours,pos.dec_degrees);
  if(!anchor)return north;
  const oriented=basis(anchor.ra_hours,anchor.dec_degrees,anchor.pa_deg);
  // Raster up is decreasing array row. A negative WCS determinant
  // (+column, +row in east/north) reflects the native right axis.
  if(anchor.parity===-1)oriented[1]=oriented[1].map(value=>-value);
  return transport(oriented,oriented[0],centre)||north;
}
// Recenter an oriented TAN chart so its cursor ray survives a scale change.
export function anchorView(frame, ray, x, y, orientation, scale){
  let best=frame, error=Infinity;
  for(let i=0;i<12;i++){
    const point=project(frame,ray);
    if(!point)break;
    const distance=Math.hypot(point[0]-x,point[1]-y);
    if(distance<error){best=frame;error=distance;}
    if(distance*scale<.002)break;
    const moved=transport(frame,lift(frame,x,y),ray);
    if(!moved)break;
    frame=viewingFrame(moved[0],orientation);
  }
  // At an orientation singularity the best approximation keeps the requested
  // chart orientation without jumping to a distant solution.
  return best;
}
export function photoFramingAngle(photo,[halfWidth,halfHeight]){
  if(!photo)return null;
  const {column_pa_deg,column_span_deg,row_span_deg}=photo;
  if(!Number.isFinite(column_pa_deg)||column_pa_deg<0||column_pa_deg>=360||
     ![column_span_deg,row_span_deg].every(span=>Number.isFinite(span)&&span>0))return null;
  const sourcePixel=Math.max(photo.column_arcsec,photo.row_arcsec)/3600;
  const sourceIsSquare=Math.abs(column_span_deg-row_span_deg)<=sourcePixel;
  const fieldIsPortrait=halfHeight>halfWidth;
  if(sourceIsSquare||halfWidth===halfHeight||fieldIsPortrait===(row_span_deg>column_span_deg)){
    return photo.pa_deg;
  }
  if(fieldIsPortrait){
    // The photo is wider along its WCS column axis. Use the column
    // pointing to the right in a non-mirrored chart as the detector top.
    return wrap(column_pa_deg+(photo.parity===-1?180:0));
  }
  // The photo's raster up becomes field right, 90° west of field top.
  return wrap(photo.pa_deg+90);
}

export function detectorHalfSize(optics){
  const increment=optics.arcsec_per_px*radians/3600;
  return [optics.width_px*increment/2,optics.height_px*increment/2];
}

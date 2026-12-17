// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {dot} from '/framing-geometry.js';

// Astropy FK5(J2000) Cartesian basis transformed to ICRS (ERFA frame bias).
const rotation=[
  [0.999999999999992, 1.1102233716270558e-7, 4.4118034248653823e-8],
  [-1.1102233290551086e-7, 0.9999999999999888, -9.647792747341901e-8],
  [-4.4118044980967715e-8, 9.64779224601013e-8, 0.9999999999999942],
];
export const toICRS=ray=>rotation.map(row=>dot(row,ray));
export const tileArea=512*512;

// Analytic ICRS ray -> HEALPix NESTED -> top-down HiPS JPEG.
// Inputs may be unnormalized. Do not bit-shift the combined order-18 index.
function spread(bits){
  bits=(bits|(bits<<8))&0x00ff00ff;
  bits=(bits|(bits<<4))&0x0f0f0f0f;
  bits=(bits|(bits<<2))&0x33333333;
  return (bits|(bits<<1))&0x55555555;
}
export function hipsAddress(x,y,z,order){
  const radialSquared=x*x+y*y, length=Math.sqrt(radialSquared+z*z);
  const sinLat=z/length, absLat=Math.abs(sinLat);
  let quadrant=Math.atan2(y,x)*(2/Math.PI);
  if(quadrant<0)quadrant+=4;
  if(quadrant>=4)quadrant=0;
  const side=512<<order, mask=side-1;
  let face,row,col;
  if(absLat<=2/3){
    const longitude=side*(.5+quadrant), latitude=side*(.75*sinLat);
    const ascending=Math.floor(longitude-latitude), descending=Math.floor(longitude+latitude);
    const a=ascending>>(order+9), b=descending>>(order+9);
    face=a===b?a|4:a<b?a:b+8;
    row=descending&mask;
    col=mask-(ascending&mask);
  }else{
    const whole=Math.floor(quadrant), fraction=quadrant-whole;
    // Stable near a pole, where 1 - absLat loses significant bits.
    const distance=side*Math.sqrt(3*radialSquared/(length*(length+Math.abs(z))));
    const a=Math.min(mask,Math.floor(fraction*distance));
    const b=Math.min(mask,Math.floor((1-fraction)*distance));
    if(z>0){face=whole;row=mask-b;col=mask-a;}
    else{face=whole+8;row=a;col=b;}
  }
  const index=face*4**order+spread(row>>9)+2*spread(col>>9);
  return index*tileArea+(row&511)*512+(col&511);
}

export function parentAddress(address){
  const tile=Math.floor(address/tileArea), pixel=address%tileArea;
  const row=(pixel>>10)+((tile&1)<<8);
  const col=((pixel&511)>>1)+((tile&2)<<7);
  return Math.floor(tile/4)*tileArea+row*512+col;
}

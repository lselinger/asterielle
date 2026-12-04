// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// A repeated cached snapshot never renews a reading. Monotonic browser age also
// handles suspended tabs and virtual-clock tests independently of wall-clock skew.
const samples=new Map();
export function sampleAge(key,stamp,reported){
  if(!stamp||!Number.isFinite(reported))return null;
  const id=key+'|'+stamp,now=performance.now();
  if(!samples.has(id)){if(samples.size>=500)samples.delete(samples.keys().next().value);samples.set(id,{at:now,age:reported});}
  const first=samples.get(id);return Math.max(reported,first.age+(now-first.at)/1000);
}

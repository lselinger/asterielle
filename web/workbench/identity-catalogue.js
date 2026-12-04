// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Factual projection of existing offline catalogue, not device/visibility data.
   Source: data/library.sqlite; SHA-256 4ba05b91427d5ee74b34fdbfd36221e1fef0aaf72ed90bbe19647aff489cddd0
   Catalogue compilation source terms: OpenNGC CC BY-SA 4.0 and existing
   source attributions in data/library-manifest.json; see Lab review notes. */
export const SPOTLIGHTS=[
  {
    "id": "NGC0224",
    "name": "Andromeda Galaxy",
    "type": "galaxy",
    "ra_hours": 0.7123194444444444,
    "dec_degrees": 41.26905555555555
  },
  {
    "id": "NGC1976",
    "name": "Great Orion Nebula",
    "type": "cluster_nebula",
    "ra_hours": 5.587911111111111,
    "dec_degrees": -5.389666666666667
  },
  {
    "id": "NGC0869",
    "name": "h Persei Cluster",
    "type": "open_cluster",
    "ra_hours": 2.3162666666666665,
    "dec_degrees": 57.11725
  }
];

/* Small UI cursor over the existing paged service, not another catalogue store.
   At most two eight-object pages remain in browser memory. No images are fetched. */
export function catalogueSpotlight({fetcher=fetch,clock=Date.now,random=Math.random,active=()=>true,onChange=()=>{},period=25000,idle=60000}={}){
 const pages=new Map(),size=8;
 let target=null,index=0,total=0,state='idle',enabled=false,busy=false,generation=0,controller=null,auth=false,nextAt=clock()+period;
 const view=()=>({target,index,total,state,busy,enabled});
 const notify=()=>onChange(view());
 function interact(){nextAt=clock()+idle;}
 async function load(wanted){
  const token=++generation;controller?.abort();controller=new AbortController();busy=true;state='loading';notify();
  const page=Math.floor(wanted/size),request=controller;
  const timeout=setTimeout(()=>request.abort(),5000);
  try{
   let data=pages.get(page);
   if(!data){
    const response=await fetcher('/api/catalogue/v1/search?'+new URLSearchParams({page:String(page),page_size:String(size)}),{signal:controller.signal,cache:'no-store'});
    if(response.status===401)auth=true;
    if(!response.ok)throw new Error('Catalogue unavailable');
    data=await response.json();
    if(!Number.isSafeInteger(data.total)||data.total<0||data.page!==page||data.page_size!==size||!Array.isArray(data.targets)||data.targets.length>size||data.targets.some(t=>typeof t.id!=='string'||typeof t.name!=='string'||!Number.isFinite(t.ra_hours)||t.ra_hours<0||t.ra_hours>=24||!Number.isFinite(t.dec_degrees)||Math.abs(t.dec_degrees)>90))throw new Error('Invalid catalogue page');
    if(token!==generation)return;
    pages.set(page,data);while(pages.size>2)pages.delete(pages.keys().next().value);
   }
   if(token!==generation)return;
   total=data.total;
   if(!total){target=null;state='empty';return;}
   const row=data.targets[wanted%size];if(!row)throw new Error('Catalogue changed; reload to browse');
   target=row;index=wanted;state='ready';
  }catch(error){if(token===generation)state='unavailable';}
  finally{clearTimeout(timeout);if(token===generation){busy=false;notify();}}
 }
 return {
  view,interact,
  ensure(){if(state==='idle')return load(0);},
  step(delta){interact();if(!busy&&total>1)return load((index+delta+total)%total);},
  retry(){auth=false;pages.clear();interact();return load(index);},
  setEnabled(value){enabled=!!value;nextAt=clock()+period;notify();},
  async tick(){if(!enabled||busy||auth||state==='unavailable'||!active()||clock()<nextAt)return;nextAt=clock()+period;if(total>1){const n=Math.floor(random()*(total-1));await load(n>=index?n+1:n);}},
  dispose(){enabled=false;generation++;controller?.abort();pages.clear();}
 };
}

// SPDX-License-Identifier: GPL-3.0-or-later
// Capture review holds at most two display rasters. Exposure originals remain in the capture library.

const $ = id => document.getElementById(id);
const OBSERVE = '/api/observe/v1';
const OPTICS = '/api/obstruction-survey/v1/optics';

async function request(path, value, csrf, signal = AbortSignal.timeout(10000)) {
  const response = await fetch(path, value === undefined ? {cache:'no-store', signal} : {
    signal, method:'POST', headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf},
    body:JSON.stringify(value),
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Survey operation could not be confirmed. Check the current state before retrying.');
  return result;
}

function draw(canvas, image, outline, edges, marks = []) {
  canvas.hidden = !image;
  if (!image) { canvas.width = canvas.height = 1; return; }
  canvas.width = image.naturalWidth;
  canvas.height = image.naturalHeight;
  const ctx = canvas.getContext('2d', {willReadFrequently:true});
  ctx.drawImage(image, 0, 0);
  if (edges) {
    const {width,height} = canvas;
    const imageData = ctx.getImageData(0,0,width,height);
    const rgb = imageData.data;
    const luminance = new Uint8Array(width*height);
    for (let i=0; i<luminance.length; i++) luminance[i] = .2126*rgb[4*i]+.7152*rgb[4*i+1]+.0722*rgb[4*i+2];
    for (let y=1; y<height-1; y++) for (let x=1; x<width-1; x++) {
      const i = y*width+x;
      const contrast = Math.abs(luminance[i+1]-luminance[i-1])+Math.abs(luminance[i+width]-luminance[i-width]);
      if (contrast > 45) rgb.set([255,191,80], i*4);
    }
    ctx.putImageData(imageData,0,0);
  }
  if (outline?.length) {
    ctx.strokeStyle='#69f5cc';
    ctx.lineWidth=2;
    ctx.beginPath();
    outline.forEach(([x,y], index) => {
      if (index === 0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
    });
    ctx.closePath();
    ctx.stroke();
  }
  ctx.fillStyle='#fff';
  for (const [x,y] of marks) ctx.fillRect(x-2,y-2,5,5);
}

export function surveyAssistance({getSite,getCsrf,setRegion,getPlacement,getTimes}) {
  const panel = $('survey-assistance');
  const frame = $('survey-frame'), compare = $('survey-other'), corners = $('survey-corners');
  const canvas = $('survey-raster'), other = $('survey-compare'), summary = $('survey-frame-status');
  const status = $('survey-capture-status'), review = $('survey-review'), alignment = $('survey-alignment');
  const grid = [...$('survey-grid').querySelectorAll('input')];
  const resume = $('survey-resume-pass'), progress = $('survey-pass-progress'), hint = $('survey-exposure-hint');
  const exportAlignment = $('survey-save-alignment');
  const start = $('survey-start-pass'), snap = $('survey-snap'), stop = $('survey-stop'), add = $('survey-add-region');
  let frames = [], capture, timer, actionPending = false, loading = null, polling = false, generation = 0;
  let images = [], model = null, pendingRegion = null, marks = [], actionError = '';
  let imageJob = Promise.resolve();
  const visible = () => panel.open && !!panel.getClientRects().length && !document.hidden;
  const row = () => frames.find(value => value.id === frame.value);
  const second = () => frames.find(value => value.id === compare.value);
  const scale = (points, photo, image) => points?.map(([x,y])=>[x*image.naturalWidth/photo.width,y*image.naturalHeight/photo.height]);
  const repaint = () => {
    const edges = $('survey-edges').checked;
    $('survey-canvases').hidden = !images[0];
    draw(canvas, images[0], images[0] && scale(pendingRegion?.outline,row(),images[0]), edges,
      images[0] && scale(marks,row(),images[0]) || []);
    draw(other, images[1], images[1] && scale(pendingRegion?.overlap,second(),images[1]), edges);
  };

  function controls() {
    const active = capture?.survey_capture?.state === 'running' && capture?.busy;
    const allowed = !!getCsrf() && !actionPending && capture?.source === 'alpaca' && !capture.busy
      && ['ready','stopped'].includes(capture.phase) && getSite() && !getSite().simulation_site;
    const environment = $('survey-environment').value;
    const confirmed = $('survey-sun').checked;
    const identified = !!getPlacement() && !!$('survey-conditions').value.trim();
    snap.disabled = !(allowed && identified && environment && confirmed);
    const [,span,first,last,step] = grid.map(input=>input.valueAsNumber);
    const positions = (Math.ceil(span/step)+(span<360?1:0))*(Math.ceil((last-first)/step)+1);
    const validPass = grid.every(input=>input.value!=='' && input.checkValidity()) && last>=first && positions<=32;
    $('survey-grid-preview').textContent = validPass ? `${positions} positions · capture originals on this observatory` :
      'Check the angle ranges and keep each pass within 32 positions.';
    start.disabled = !(allowed && identified && environment === 'indoor' && confirmed && validPass);
    exportAlignment.disabled = !model;
    const chosen = row()?.survey;
    const completed = frames.filter(item=>item.survey.run_id===chosen?.run_id).length;
    resume.disabled = !(allowed && confirmed && chosen?.grid && completed<chosen.total &&
      chosen.environment===environment && chosen.placement===getPlacement() &&
      chosen.conditions===$('survey-conditions').value.trim());
    stop.disabled = actionPending || !active;
    add.disabled = !pendingRegion?.usable || !model || model.source !== 'outdoor_reference'
      || row()?.survey.environment !== 'outdoor' || getSite()?.id !== row()?.survey.site
      || getPlacement() !== row()?.survey.placement || !$('survey-region-kind').value;
  }

  function showCapture() {
    const run = capture?.survey_capture;
    status.textContent = actionError || (run ? [
      run.state === 'running' ? capture.status : `Pass ${run.state.replaceAll('_',' ')}`,
      `${run.completed.length} of ${run.total} frames saved`,
      run.error,
    ].filter(Boolean).join(' · ') : capture?.source === 'alpaca' ?
      'Enter the placement and conditions, choose the environment, and confirm clearance.' : 'Connect the S30 Pro in Terrestrial, or review previously saved frames.');
    progress.hidden = !run;
    if (run) {
      progress.max=run.total;
      progress.value=run.completed.length;
      const latest=run.completed.at(-1)?.quality;
      if (latest) {
        const exposure = Number($('survey-exposure').value);
        const top = (100*latest.p998/65535).toFixed(1);
        const clipped = 100*latest.full_scale_fraction;
        let advice='Review structure and glare in the saved frame.';
        if (clipped>.5 || latest.p998>=.99*65535) advice=exposure>.05?'Highlights are near the 16-bit ceiling. Try a shorter exposure.':'Highlights are near the 16-bit ceiling. Avoid direct glare.';
        else if (latest.p998<3277) advice=exposure<5?'Low signal in this field. Try the next longer exposure if more structure is needed.':
          'Low signal at the longest survey setting. Add light if appropriate for terrestrial review.';
        hint.textContent=`Measured 99.8th percentile ${top}% of 16-bit range · ${clipped.toFixed(2)}% at full scale. ${advice}`;
      }
      document.dispatchEvent(new CustomEvent('asterielle:survey-frames',{detail:{site:run.site,targets:run.completed}}));
    }
    controls();
  }

  async function poll() {
    clearTimeout(timer);timer=null;
    if (!visible() || actionPending || polling) return;
    polling=true;
    const previous = capture?.survey_capture?.completed.length;
    try {
      capture = await request(OBSERVE);
      if (actionPending || !visible()) return;
      showCapture();
      if (capture.survey_capture?.completed.length > (previous ?? 0)) await list();
    } catch (error) {
      status.textContent = error.message;
      capture = null;
      controls();
    }
    finally {polling=false;}
    if (visible() && !actionPending) timer = setTimeout(poll,capture?.busy?1100:4200);
  }

  async function operate(action) {
    clearTimeout(timer);
    actionPending = true;
    actionError = '';
    controls();
    try {
      const state = action === 'survey_stop' ? {action} : {
        action:'survey_capture', site:getSite()?.id, placement:getPlacement(),
        conditions:$('survey-conditions').value.trim(), environment:$('survey-environment').value,
        clear_of_sun:$('survey-sun').checked, seconds:Number($('survey-exposure').value),
        grid:action === 'pass' ? grid.map(input=>input.valueAsNumber) : null,
        ...(action==='resume'?{resume:frame.value}:{}),
      };
      capture = await request(OBSERVE,state,getCsrf());
      showCapture();
    } catch (error) {
      actionError=error.message;
      status.textContent=actionError;
    } finally {
      actionPending=false;
      controls();
      if (visible()) timer=setTimeout(poll,1100);
    }
  }

  function list() {
    if (!loading)loading=fetchList().finally(()=>{loading=null;});
    return loading;
  }

  async function fetchList() {
    try {
      const result = await request('/api/captures/v1');
      if (!visible()) return;
      const site = getSite()?.id;
      frames = (result.captures || []).filter(item=>item.survey?.site === site && item.camera===1
        && item.source==='native_alpaca' && item.state==='available');
      for (const select of [frame,compare]) {
        const selected = select.value;
        select.replaceChildren(new Option(select === frame ? 'Choose a survey frame' : 'No comparison',''));
        for (const item of frames) {
          const r = item.survey;
          select.add(new Option(`${r.index}/${r.total} · ${r.before.map(a=>a.toFixed(1)+'°').join(' / ')} · ${r.environment} · ${item.received_at?.slice(0,19) || 'saved frame'}`,item.id));
        }
        if (frames.some(item=>item.id===selected)) select.value=selected;
      }
      if (!frames.length) summary.textContent='No pose-tagged Wide Angle frame here. Capture a new frame, or use the manual angular editor.';
      if (images[0] && !row()) await loadImages();
      controls();
      const last=frames.at(0)?.survey;
      if(last && !capture?.busy)document.dispatchEvent(new CustomEvent('asterielle:survey-frames',{
        detail:{site,targets:frames.filter(item=>item.survey.run_id===last.run_id).map(item=>item.survey)},
      }));
    } catch (error) {
      summary.textContent=error.message;
    }
  }

  async function loadPreview(photo) {
    const response = await fetch('/api/captures/v1/'+photo.id+'/preview'+($('survey-structure').checked?'?view=structure':''),{signal:AbortSignal.timeout(12000)});
    if (!response.ok) {
      const notice = await response.json();
      throw Error(notice.error || 'The capture could not be rendered. Check the original in Sessions & Images.');
    }
    const source = URL.createObjectURL(await response.blob());
    try {
      const image = new Image();
      image.src=source;
      await image.decode();
      return image;
    } finally { URL.revokeObjectURL(source); }
  }

  function loadImages() {
    const epoch = ++generation;
    const current = row(), neighbor = second();
    marks = []; pendingRegion = null; corners.value = ''; images = [];
    controls();repaint();
    const description = current ? `${current.survey.placement} · ${current.survey.conditions} · encoder pose; image is not an angular measurement.` : '';
    summary.textContent = description;
    // The shared capture renderer has a single resource slot. Serialize both
    // views and skip obsolete selections before starting a new request.
    imageJob = imageJob.then(async ()=>{
      if (!current || epoch!==generation) return;
      const original=$('survey-original');
      original.hidden=false;original.href='/api/captures/v1/'+current.id+'/fits';
      for (const [index, photo] of [current,neighbor].entries()) {
        if (!photo || epoch!==generation) break;
        try {
          const image = await loadPreview(photo);
          if (epoch!==generation) break;
          images[index]=image;
          repaint();
        } catch(error) {
          if (epoch===generation) summary.textContent=description+' '+error.message;
          break;
        }
      }
    });
    return imageJob;
  }

  async function fit() {
    const item = row(), epoch = generation;
    try {
      const lens = JSON.parse($('survey-lens').value);
      const rows = $('survey-ties').value.trim().split('\n').filter(Boolean).map(line=>{
        const parts=line.split(',').map(part=>part.trim());
        if (parts.length!==7 || parts.slice(0,6).some(part=>part==='')) throw Error('Each tie point needs six numbers and fit or check.');
        return [...parts.slice(0,6).map(Number),parts[6]];
      });
      if (!item || lens.width!==item.width || lens.height!==item.height) throw Error('Select a survey frame with the same native raster dimensions as the lens profile.');
      const {measured,expires} = getTimes();
      model=null; pendingRegion=null;
      controls(); repaint();
      const result=await request(OPTICS,{action:'fit',lens,rows,source:$('survey-optical-source').value,
        uncertainty:$('survey-error-bound').valueAsNumber,north_offset:$('survey-north-offset').valueAsNumber,
        measured,expires,instrument:item.survey.instrument,site:item.survey.site,placement:item.survey.placement},getCsrf());
      if (epoch!==generation) return;
      model=result;controls();
      alignment.textContent=`Alignment ${model.id.slice(0,12)} · fit ${model.fit_residual.toFixed(2)}° · independent check ${model.check_residual.toFixed(2)}° · reference bound ${model.reference_uncertainty}° · valid through ${model.expires_utc}`;
    } catch(error) { alignment.textContent=error.message; }
  }

  function matches(item) {
    return item && row() && model && item.width===model.lens.width && item.height===model.lens.height
      && item.survey.instrument===model.instrument && item.survey.placement===model.placement
      && item.survey.site===model.site
      && item.survey.environment===row().survey.environment;
  }

  async function project() {
    const item = row(), neighbor = second(), epoch = generation;
    pendingRegion=null;
    controls();repaint();
    try {
      if (!matches(item) || !images[0]) throw Error('Fit or restore an alignment for this instrument and raster first.');
      const parts=corners.value.split(',').map(value=>value.trim());
      if (parts.length!==4 || parts.some(value=>!value)) throw Error('Choose two image points or enter their four pixel coordinates.');
      const values=parts.map(Number);
      const result=await request(OPTICS,{action:'preview',model,encoder:item.survey.before,
        pixels:[values.slice(0,2),values.slice(2)],overlap:matches(neighbor)?neighbor.survey.before:null},getCsrf());
      if (epoch!==generation) return;
      pendingRegion=result;
      const {azimuth,span,lower,upper,uncertainty,usable,overlap}=result;
      review.textContent=`Bearing ${azimuth.toFixed(2)}° for ${span.toFixed(2)}° clockwise · elevation ${lower.toFixed(2)}–${upper.toFixed(2)}° · margin ${uncertainty.toFixed(2)}°. `+
        (usable?'Review the entire marked region. Use smaller separate regions for overhangs or openings.':'The estimated uncertainty leaves no usable interior. Choose better reference points or a larger verified region.')+
        (overlap?' The outline also fits the comparison view.':'')+
        (model.source==='outdoor_reference'?'':' This alignment is for visual review only.');
      repaint();controls();
    } catch (error) { review.textContent=error.message; }
  }

  const clearReview = () => {
    generation++;
    frame.replaceChildren(new Option('Choose a survey frame',''));
    compare.replaceChildren(new Option('No comparison',''));
    frames=[];images=[];marks=[];pendingRegion=null;
    $('survey-original').hidden=true;
    clearTimeout(timer);timer=null;
    repaint();
  };
  panel.addEventListener('toggle',()=>{ if (panel.open) { void poll(); void list(); } else clearReview(); });
  document.addEventListener('visibilitychange',()=>{ if (document.hidden) clearTimeout(timer); else if (visible()) void poll(); });
  document.addEventListener('close',event=>{if (event.target.id==='desk-site') clearReview();},true);
  window.addEventListener('pagehide',clearReview);
  grid.forEach(input=>input.oninput=controls);
  exportAlignment.onclick=()=>{
    if (!model) return;
    const file = URL.createObjectURL(new Blob([JSON.stringify(model,null,2)],{type:'application/json'}));
    const link = document.createElement('a');
    link.href=file;link.download='wide-angle-alignment-'+model.id.slice(0,12)+'.json';link.click();
    setTimeout(()=>URL.revokeObjectURL(file),4000);
  };
  $('survey-load-alignment').onchange=async event=>{
    const file=event.target.files[0], epoch=++generation;
    event.target.value='';
    if (!file) return;
    try {
      if (file.size>12000) throw Error('Choose one saved alignment JSON file.');
      const value=await request(OPTICS,{action:'validate',model:JSON.parse(await file.text())},getCsrf());
      if (epoch!==generation) return;
      model=value;pendingRegion=null;
      alignment.textContent=`Loaded ${model.source.replaceAll('_',' ')} alignment ${model.id.slice(0,12)} · valid through ${model.expires_utc}`;
      repaint();controls();
    } catch(error) {alignment.textContent=error.message;}
  };
  $('survey-environment').onchange=controls;
  $('survey-instrument').addEventListener('input',controls);
  $('survey-conditions').oninput=controls;
  $('survey-sun').onchange=controls;
  $('survey-edges').onchange=repaint;
  $('survey-structure').onchange=loadImages;
  function preset(){
    const mode=$('survey-preset').value;
    const templates={sector:[0,90,18,42,24],ring:[0,360,20,20,30],rows:[0,360,18,48,30]};
    if(templates[mode])grid.forEach((input,index)=>{input.value=templates[mode][index];});
    $('survey-custom-grid').open=mode==='custom';
    controls();
  }
  $('survey-preset').onchange=preset;
  $('survey-apply-preset').onclick=preset;
  $('survey-find').onclick=async()=>{await list();if (row()) await loadImages();};
  $('survey-align').onclick=fit;
  $('survey-project').onclick=project;
  $('survey-region-kind').onchange=controls;
  frame.onchange=compare.onchange=loadImages;
  corners.oninput=()=>{pendingRegion=null;controls();};
  snap.onclick=()=>operate('single');
  start.onclick=()=>operate('pass');
  resume.onclick=()=>operate('resume');
  stop.onclick=()=>operate('survey_stop');
  for (const id of ['survey-lens','survey-ties','survey-error-bound','survey-optical-source','survey-north-offset']) {
    $(id).oninput=()=>{generation++;model=null;pendingRegion=null;controls();};
  }
  add.onclick=()=>{
    if (add.disabled || !row()) return;
    try {
      setRegion(pendingRegion,$('survey-region-kind').value,model,row().id);
      pendingRegion=null;controls();repaint();
      review.textContent='Region added to the draft. Review the angular map and save it explicitly.';
    } catch(error) {review.textContent=error.message;}
  };
  canvas.onclick=event=>{
    if (!row()) return;
    const box=canvas.getBoundingClientRect(), item=row();
    if (marks.length===2) marks=[];
    marks.push([Math.round((event.clientX-box.x)*item.width/box.width),
      Math.round((event.clientY-box.y)*item.height/box.height)]);
    corners.value=marks.flat().join(', ');
    pendingRegion=null;controls();repaint();
    if(marks.length===2&&model)void project();
  };
  return {
    async selectFrame(id){
      await list();
      if (frames.some(item=>item.id===id)) {frame.value=id;await loadImages();return;}
      // Older supporting originals remain accessible through the authenticated
      // FITS link even when the recent capture picker is full.
      summary.textContent='This supporting frame is outside the current capture list. Use its original FITS link on Sky Dome.';
    },
    reset:clearReview, redraw:()=>{controls();if (visible() && !timer) void poll();},
    restore(value){model=value || null;alignment.textContent=model ? 'Loaded saved alignment '+model.id.slice(0,12)+'.' : '';controls();},
  };
}

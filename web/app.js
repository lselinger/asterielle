// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {installDeveloperModels} from '/developer-models.js';
import {historyActive,paintSavedCapture} from '/existing-preview.js';
// Native modules, no runtime dependencies. All remote input is validated before rendering.
import {renderSimulator} from '/observatory.js';
import {createLiveDashboard} from '/live-dashboard.js';
/** @typedef {'idle'|'imaging'|'stale'|'disconnected'|'low-battery'|'unsupported-camera'} Scenario */
/** @typedef {{scenario: Scenario, started: number}} SimulationState Per-device browser state. */
const scenarios = ['idle', 'imaging', 'stale', 'disconnected', 'low-battery', 'unsupported-camera'];
const $ = (id) => document.getElementById(id);
const text = (id, value) => { if($(id).textContent !== value)$(id).textContent = value; };
// Shareable fixture URLs accept only known simulation IDs, never remote endpoints.
const initialScenario = new URLSearchParams(location.search).get('scenario');
const deviceStates = new Map();
let selectedDeviceId = null;
const supportStates = ['verified', 'unknown', 'unsupported'];
const availabilityStates = ['available', 'stale', 'disconnected', 'unavailable'];
const isDeviceId = value => typeof value === 'string' && /^sim:[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value);
const validCapability = c => c && supportStates.includes(c.support) && availabilityStates.includes(c.availability)
  && (c.reason === null || typeof c.reason === 'string')
  && (c.support === 'verified' || c.availability === 'unavailable');
const known = (s, key) => s.capabilities[key].support === 'verified';
let generation = 0;
const live = createLiveDashboard(() => {
  generation++;$('dashboard').hidden=true;
  if(!live.active())poll();
});

function validDate(value) { return typeof value === 'string' && Number.isFinite(Date.parse(value)); }
function finite(value) { return typeof value === 'number' && Number.isFinite(value); }

/** Validate the fields consumed by this dashboard; reject non-simulator responses. */
export function validateSnapshot(s) {
  const t = s?.telemetry, p = s?.preview, c = s?.capabilities, session = s?.session;
  if (s?.schema_version !== 2 || s.source !== 'simulated' || !scenarios.includes(s.scenario)
      || !['connected', 'disconnected'].includes(s.connection) || !validDate(s.clock)
      || !s.device || !isDeviceId(s.device.device_id) || !['name', 'model', 'backend'].every(k => typeof s.device[k] === 'string')
      || !t || !['fresh', 'stale'].includes(t.freshness) || !validDate(t.sampled_at)
      || !['age_seconds', 'battery_percent', 'ra_hours', 'dec_degrees'].every(k => finite(t[k]))
      || !c || !['preview', 'battery', 'temperature', 'storage', 'pointing', 'tracking', 'physical_control'].every(k => validCapability(c[k]))
      || ![['temperature', 'temperature_c'], ['storage', 'storage_free_gb']].every(([cap, field]) => c[cap].support === 'verified' ? finite(t[field]) : t[field] === null)
      || typeof t.tracking !== 'boolean' || typeof t.coordinate_frame !== 'string'
      || c.physical_control.support !== 'unsupported'
      || !p || typeof p.available !== 'boolean' || p.available !== (c.preview.support === 'verified')
      || !['fresh', 'stale', 'unavailable'].includes(p.freshness)
      || (p.available && (p.url !== '/synthetic.svg' || !validDate(p.captured_at) || !finite(p.age_seconds)
          || !['width', 'height'].every(k => finite(p[k]) && p[k] > 0) || typeof p.kind !== 'string' || typeof p.camera !== 'string'))
      || (!p.available && typeof p.reason !== 'string')
      || !Array.isArray(s.cameras) || s.cameras.length !== 2
      || !s.cameras.every((camera, index) => typeof camera?.name === 'string'
          && camera.camera_id === `${s.device.device_id}/${index === 0 ? 'tele' : 'wide'}`
          && validCapability(camera.capabilities?.preview))
      || p.camera_id !== `${s.device.device_id}/tele`
      || !session || !['idle', 'imaging', 'unknown'].includes(session.phase)
      || !['elapsed_seconds', 'planned_seconds', 'frames'].every(k => finite(session[k]) && session[k] >= 0)
      || !(session.target === null || typeof session.target === 'string')
      || !(session.exposure_seconds === null || finite(session.exposure_seconds))
      || !Array.isArray(s.events) || !s.events.every(e => validDate(e.at) && typeof e.message === 'string')) {
    throw new Error('Invalid simulator response');
  }
  return s;
}

function time(value) { return new Date(value).toISOString().slice(11, 19); }
function duration(seconds) { return `${Math.floor(seconds / 60)}m ${seconds % 60}s`; }
function tag(id, label, warning = false) {
  text(id, label);
  $(id).className = `tag ${warning ? 'warning' : 'good'}`;
}

function render(s) {
  text('operating-source','◌ Simulated view · no automatic telescope connection');
  text('workspace-mode-caption','Simulator preview · v0.1');
  text('preview-provenance','SYNTHETIC');document.querySelector('.watermark').hidden=false;
  text('dashboard-control-note','Simulation only. No physical controls or schedule execution.');
  text('dashboard-footer-source','All telescope values and imagery are synthetic.');
  document.querySelector('.activity-panel .tag').textContent='FIXTURE LOG';
  document.querySelector('.fixture-clock span').textContent='Virtual clock · UTC';
  const t = s.telemetry, p = s.preview, session = s.session;
  const stale = t.freshness === 'stale';
  const disconnected = s.connection === 'disconnected';
  let message = 'Simulated telemetry is fresh. Explore a fixture; nothing connects to a telescope.';
  if (stale) message = `Stale simulated telemetry · last sample ${time(t.sampled_at)} UTC. Values below are cached.`;
  if (disconnected) message = 'Simulated telescope disconnected. Last known values are cached; device activity is unknown.';
  if (s.scenario === 'low-battery') message = 'Low battery fixture · 12% remaining. This is a synthetic warning, not a hardware reading.';
  if (!p.available && !stale && !disconnected) message = 'Camera unsupported in this fixture. Telescope telemetry remains available.';
  text('connection-banner', message);
  $('connection-banner').className = `banner ${stale || s.scenario === 'low-battery' ? 'warning' : ''}`;
  text('device-model', s.device.model);
  text('backend', s.device.backend);
  const wide = s.cameras.find(camera => camera.camera_id.endsWith('/wide'));
  text('camera-profile', `Wide camera · ${wide.capabilities.preview.support === 'unknown' ? 'capability unknown' : 'unsupported in this fixture'}`);
  text('preview-title', s.device.model.startsWith('S30 Pro') ? 'Andromeda, imagined' : 'Synthetic sky study');
  text('telescope-title', s.device.name);
  tag('telemetry-freshness', disconnected ? 'DISCONNECTED · CACHED' : stale ? 'STALE' : 'FRESH · SIMULATED', stale);
  const metrics = [
    ['Battery', `${t.battery_percent}%`, 'battery', t.battery_percent < 20],
    ['Sensor temperature', known(s, 'temperature') ? `${t.temperature_c.toFixed(1)} °C` : '', 'temperature'],
    ['Free storage', known(s, 'storage') ? `${t.storage_free_gb.toFixed(1)} GB` : '', 'storage'],
    ['Tracking', t.tracking ? 'Tracking' : 'Idle', 'tracking'],
    ['Right ascension', `${t.ra_hours.toFixed(3)} h`, 'pointing'],
    ['Declination', `${t.dec_degrees.toFixed(3)}°`, 'pointing'],
  ];
  $('telemetry').replaceChildren(...metrics.map(([label, value, capability, warning]) => {
    const row = document.createElement('div'), dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = label;
    dd.textContent = known(s, capability) ? `${value}${stale ? ' · cached' : ''}`
      : s.capabilities[capability].support === 'unknown' ? 'Unknown · not reported' : 'Unavailable · unsupported';
    if (warning || stale) dd.className = 'warning';
    row.append(dt, dd); return row;
  }));
  text('telemetry-time', `Sample ${time(t.sampled_at)} UTC · age ${t.age_seconds}s · ${t.coordinate_frame}`);
  if(!historyActive()){
  $('preview').hidden = !p.available;
  if (p.available) {
    const img = $('preview');
    if (img.getAttribute('src') !== p.url) img.setAttribute('src', p.url);
    img.alt = 'Synthetic star field with an illustrated spiral galaxy; not a telescope photograph.';
  } else {
    $('preview').removeAttribute('src');
  }
  $('preview').parentElement.classList.toggle('unavailable', !p.available);
  $('preview-empty').hidden = p.available;
  // Frame freshness is independent of telemetry (idle has fresh data but an old frame).
  $('preview-warning').hidden = !p.available || p.freshness !== 'stale';
  text('preview-warning', p.available && p.freshness === 'stale'
    ? `⚠ Stale preview · retained synthetic frame · ${p.age_seconds}s old. Not a current view.` : '');
  text('preview-reason', p.reason ?? '');
  text('preview-kind', p.available ? p.kind : 'Camera capability unavailable');
  text('preview-camera', p.available ? `${p.camera} · ${p.width} × ${p.height}` : 'No substitute camera selected');
  tag('preview-freshness', p.available ? `${p.freshness.toUpperCase()} FRAME` : 'UNSUPPORTED', p.freshness !== 'fresh');
  text('preview-time', p.available ? `Synthetic capture ${time(p.captured_at)} UTC · frame age ${p.age_seconds}s` : 'No camera frame or capture timestamp available.');
  }
  tag('phase', session.phase.toUpperCase(), disconnected || stale);
  text('target', session.target ?? 'Ready for a simulated night');
  text('session-description', disconnected ? 'Connection lost in this fixture. Previous activity is unknown.' : session.phase === 'idle' ? 'No acquisition running. The preview is a retained synthetic frame.' : `Synthetic stacking · ${session.exposure_seconds}s exposures${stale ? ' · last known status' : ''}`);
  $('session-progress').hidden = disconnected || session.phase === 'idle';
  $('progress-label').hidden = $('session-progress').hidden;
  $('session-progress').max = session.planned_seconds;
  $('session-progress').value = Math.min(session.elapsed_seconds, session.planned_seconds);
  text('elapsed', disconnected ? 'Elapsed unavailable' : `${duration(session.elapsed_seconds)}${stale ? ' · cached' : ' elapsed'}`);
  text('frames', disconnected ? 'Frames unavailable' : `${session.frames} simulated frames${stale ? ' · cached' : ''}`);
  $('events').replaceChildren(...s.events.map(e => {
    const li = document.createElement('li'), stamp = document.createElement('time'), message = document.createElement('span');
    stamp.dateTime = e.at; stamp.textContent = time(e.at); message.textContent = e.message;
    li.append(stamp, message); return li;
  }));
  text('clock', s.clock.replace('T', ' ').replace('Z', ' UTC'));
  $('dashboard').dataset.deviceId = s.device.device_id;
  $('dashboard').hidden = false;
  renderSimulator(s);paintSavedCapture();
  if(live.warning()){
    text('operating-source','SIMULATOR VIEW · ACTIVE OR UNCERTAIN LIVE LINK');
    text('connection-banner',live.warning());$('connection-banner').className='banner warning';
  }
}

async function json(url) {
  const response = await fetch(url, { signal: AbortSignal.timeout(4000), cache: 'no-store' });
  if (!response.ok) throw new Error(`Local service returned ${response.status}`);
  return response.json();
}

async function poll() {
  const contextId=live.context()?.simulator_device_id;
  if(contextId&&deviceStates.has(contextId)&&contextId!==selectedDeviceId){
   selectedDeviceId=contextId;$('device-selector').value=contextId;generation++;
  }
  if(live.active()||!selectedDeviceId)return;
  const requestGeneration = generation;
  const deviceId = selectedDeviceId;
  const state = deviceStates.get(deviceId);
  const scenario = state.scenario;
  try {
    const tick = Math.min(86400, Math.floor((performance.now() - state.started) / 1000));
    const s = validateSnapshot(await json(`/api/v2/snapshot?device_id=${encodeURIComponent(deviceId)}&scenario=${encodeURIComponent(scenario)}&tick=${tick}`));
    if (s.device.device_id !== deviceId || s.scenario !== scenario || s.tick !== tick) throw new Error('Mismatched simulator observation');
    if (requestGeneration === generation && selectedDeviceId === deviceId) render(s);
  } catch (error) {
    if (requestGeneration === generation) {
      // Hide all unqualified values immediately; never leave a fresh-looking snapshot on failure.
      $('dashboard').hidden = true;
      text('connection-banner', `${live.warning()||'No new hardware action was requested.'} Local simulator unavailable. Check the development terminal; retrying the simulator every 2 seconds.`);
      $('connection-banner').className = 'banner error';
    }
  }
}

async function start() {
  try {
    const [data, inventory] = await Promise.all([json('/api/v1/scenarios'), json('/api/v2/devices')]);
    if (inventory.source !== 'simulated' || !Array.isArray(inventory.devices) || inventory.devices.length < 2
        || !inventory.devices.every(d => isDeviceId(d.device_id) && d.source === 'simulated' && typeof d.name === 'string' && typeof d.model === 'string')
        || new Set(inventory.devices.map(d => d.device_id)).size !== inventory.devices.length) throw new Error('Invalid device inventory');
    for (const device of inventory.devices) deviceStates.set(device.device_id, {scenario: 'idle', started: performance.now()});
    const requestedDevice = new URLSearchParams(location.search).get('device_id');
    selectedDeviceId = deviceStates.has(requestedDevice) ? requestedDevice : inventory.devices[0].device_id;
    deviceStates.get(selectedDeviceId).scenario = scenarios.includes(initialScenario) ? initialScenario : 'idle';
    $('device-selector').replaceChildren(...inventory.devices.map(d => {
      const option = document.createElement('option'); option.value = d.device_id;
      option.textContent = `${d.name} · ${d.model}`; return option;
    }));
    $('device-selector').value = selectedDeviceId;
    if (data.source !== 'simulated' || !Array.isArray(data.scenarios) || data.scenarios.length !== scenarios.length
      || !data.scenarios.every(s => scenarios.includes(s.id) && typeof s.label === 'string')) throw new Error('Invalid fixture list');
    $('scenario').replaceChildren(...data.scenarios.map(s => {
      const option = document.createElement('option'); option.value = s.id; option.textContent = s.label; return option;
    }));
    $('scenario').disabled = false;
    $('scenario').value = deviceStates.get(selectedDeviceId).scenario;
    $('device-selector').disabled = true;
    $('device-selector').closest('.scenario-field').hidden=true;
    const refreshSelection = () => {
      generation++;
      $('dashboard').hidden = true;
      delete $('dashboard').dataset.deviceId;
      text('connection-banner', 'Loading selected simulated device…');
      poll();
    };
    $('scenario').addEventListener('change', () => {
      deviceStates.set(selectedDeviceId, {scenario: $('scenario').value, started: performance.now()});
      refreshSelection();
    });
    $('device-selector').addEventListener('change', () => {
      selectedDeviceId = $('device-selector').value;
      $('scenario').value = deviceStates.get(selectedDeviceId).scenario;
      refreshSelection();
    });
    await poll();
    // Serialize scheduled requests; scenario changes are protected by generation IDs.
    const next = async () => { await poll(); setTimeout(next, 2000); };
    setTimeout(next, 2000);
  } catch {
    text('connection-banner', 'Could not load simulation fixtures. Check the local service and reload this page.');
    $('connection-banner').className = 'banner error';
  }
}

start();

installDeveloperModels();

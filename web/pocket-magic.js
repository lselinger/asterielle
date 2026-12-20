// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
export const active = new Set(['waiting','connecting','running','reassessing','pausing','stopping','stowing']);
export const resumable = new Set(['paused','interrupted']);
export const modes = {
  holodeck:'Holodeck · simulated acquisition',
  recorded:'Recorded Sky · genuine archived exposures',
  attended:'Attended Observe review',
  physical:'Supervised physical programme',
};

export function installPocketMagic(post, refresh) {
  const panel = document.getElementById('pocket-magic');
  let run, pending = false;
  const status = panel.querySelector('p');
  const feedback = panel.querySelector('output');
  const controls = [...panel.querySelectorAll('button')];
  function paint(value) {
    run = value;
    panel.hidden = !run;
    if (!run) return;
    status.textContent = [modes[run.kind], run.target, run.reason].filter(Boolean).join(' · ');
    for (const control of controls) {
      const action = control.dataset.magic;
      control.hidden = action === 'resume' ? !resumable.has(run.state) || (run.kind==='physical' && run.state==='interrupted')
        : action === 'pause' ? !['running','connecting','waiting','reassessing'].includes(run.state)
        : ['completed','stopped','held'].includes(run.state);
      control.disabled = pending;
    }
  }
  for (const control of controls) control.addEventListener('click', async () => {
    if (!run || pending) return;
    const id = run.id;
    pending = true;
    paint(run);
    feedback.textContent = 'Sending request…';
    try {
      await post('/api/magic/v1',{action:control.dataset.magic,run:id},AbortSignal.timeout(15000));
      feedback.textContent = 'Request accepted.';
    } catch {
      feedback.textContent = 'Request unconfirmed. Check the current programme before retrying.';
    } finally {
      pending = false;
      paint(run);
      void refresh();
    }
  });
  return paint;
}

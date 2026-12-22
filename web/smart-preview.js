// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {formatDuration} from '/planner-model.js';
import {acquisitionCadenceLabel} from '/acquisition-budget.js';
import {bindOptimizationReport} from '/smart-optimize.js';

const duration = milliseconds => formatDuration(Math.round(milliseconds / 1000));
function element(tag, text, className) {
  const result = document.createElement(tag);
  if (text) result.textContent = text;
  if (className) result.className = className;
  return result;
}
function action(text, callback) {
  const button = element('button', text);
  button.type = 'button';
  button.addEventListener('click', callback);
  return button;
}

const constraints = {
  darkness:'astronomical darkness', visibility:'minimum altitude or selected directions',
  skyline:'known skyline clearance', opportunity:'calculated observing opportunity',
  weather:'favourable forecast hours',
};
const reasons = {
  outside_opportunity:'No usable window',
  fragmented_opportunity:'Usable time is split across separate windows',
  insufficient_time:'Too little usable time',
  competing_allocations:'Other targets compete for the same time',
  fixed_occupancy:'A fixed allocation occupies part of the window',
  fixed_duration:'The fixed allocation is shorter than the goal',
  ...constraints,
};

export function createSmartPreview({snapshot, inspect, applyDraft, verify, targetName, exactRange, focusReturn}) {
  const dialog = element('dialog', '', 'desk-dialog smart-preview');
  dialog.id = 'smart-optimize-preview';
  const header = element('div', '', 'desk-dialog-bar');
  const title = element('h2', 'SMART Optimize');
  title.id = 'smart-optimize-title';
  dialog.setAttribute('aria-labelledby', title.id);
  const close = action('Close', () => dialog.close());
  header.append(title, close);
  const status = element('p', '', 'smart-preview-status');
  status.setAttribute('role', 'status');
  const content = element('div');
  const footer = element('div', '', 'button-row smart-preview-actions');
  const cancel = action('Cancel', () => dialog.close());
  const apply = action('Apply Optimization', accept);
  apply.className = 'primary-action';
  footer.append(cancel, apply);
  dialog.append(header, status, content, footer);
  document.body.append(dialog);

  let worker, handle, origin, pending, settle;
  function clear() {
    worker?.terminate();
    worker = null;
    settle?.(null);
    settle = null;
    handle?.cancel();
    handle = null;
    origin = null;
    pending = null;
  }
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    clear();
    focusReturn();
  });
  function stale() {
    clear();
    status.textContent = 'The plan, survey or forecast changed. Review the observing windows and Weather outlook, then run SMART Optimize again.';
    apply.hidden = true;
    content.replaceChildren();
  }
  async function accept() {
    const proposal=handle;
    if(!proposal||apply.disabled)return;
    apply.disabled=true;
    try {
      await verify();
      if(!dialog.open||handle!==proposal)return;
      const edit=proposal.accept(snapshot());
      applyDraft(edit);
      dialog.close();
    } catch(error) {
      if(dialog.open&&handle===proposal){
        stale();
        if(error.message!=='stale_proposal')status.textContent=error.message;
      }
    } finally {
      apply.disabled=false;
    }
  }
  function comparison(report, count) {
    const table = element('table', '', 'smart-comparison');
    const heading = table.createTHead().insertRow();
    for (const label of ['Plan check','Current draft','SMART result']) {
      const cell = element('th', label);
      cell.scope = 'col';
      heading.append(cell);
    }
    const body = table.createTBody();
    const time = value => value === null ? 'Invalid draft' : duration(value);
    const coverage = data => data.valid ? data.goals_covered_by_wall_time + ' of ' + count : 'Invalid draft';
    for (const [label, before, after] of [
      ['Allocated wall time', time(report.before.occupied_ms), time(report.after.occupied_ms)],
      ['Estimated integration toward goals', time(report.before.goal_coverage_ceiling_ms), time(report.after.goal_coverage_ceiling_ms)],
      ['Goals covered at estimated cadence', coverage(report.before), coverage(report.after)],
      ['Scheduled entries', report.before.blocks, report.after.blocks],
      ['Schedule issues', report.issues.length, 0],
    ]) {
      const row = body.insertRow();
      const cell = element('th', label);
      cell.scope = 'row';
      row.append(cell, element('td', String(before)), element('td', String(after)));
    }
    return table;
  }
  function render(report, input) {
    const count = input.plan.items.length;
    if (!report.after) {
      status.textContent = 'Review the conflicting fixed allocations before optimizing.';
      return;
    }
    const headlines = {
      feasible_proposal:report.before.valid ? 'SMART found a better allocation.' : 'SMART found a valid replacement for this draft.',
      already_satisfactory:'This schedule already covers every goal at the estimated cadence.',
      no_improvement_found:'SMART found no meaningful improvement.',
      no_allocation:'None of the current entries can be allocated under these constraints.',
    };
    status.textContent = headlines[report.status];
    apply.hidden = !report.proposal;
    const overview=element('div','','smart-overview');
    const summary=element('div','','smart-summary');
    summary.append(comparison(report,count));
    overview.append(summary);
    content.append(overview);
    const idle = element('p', '', 'smart-idle');
    idle.append(
      element('span', duration(report.previously_idle_now_allocated_ms) + ' newly allocated'),
      element('span', duration(report.usable_unallocated_ms) + ' usable but unallocated'),
      element('span', duration(report.unavoidable_idle_ms) + ' unavoidable idle'),
    );
    summary.append(idle);
    const identities = new Set(input.plan.items.map(item => item.target_id)).size;
    summary.append(element('p', identities + ' targets retained across ' + count +
      ' plan entries. Estimates include recurring frame overhead. Setup, transitions, finalization and frame rejection can reduce achievable integration.', 'small'));
    const sources=new Set(report.entries.map(entry=>acquisitionCadenceLabel(entry.cadence)));
    summary.append(element('p',[...sources].join(' · '),'small'));
    if (report.goal_assessment === 'infeasible') {
      summary.append(element('p', report.capacity_shortfall_ms
        ? 'The goals exceed the total usable time by at least ' + duration(report.capacity_shortfall_ms) + '. Review the affected entries below.'
        : 'The current constraints prevent full coverage of every goal. Review the affected entries below.', 'smart-constraint'));
    } else if (report.goal_assessment === 'not_proven') {
      summary.append(element('p', 'The search did not find full coverage. Other feasible allocations may exist.', 'smart-constraint'));
    }
    summary.append(element('p', report.search.coverage_counts_proven
      ? 'Best possible coverage counts under SMART’s objectives. Timing and geometry are the best found.'
      : 'Best schedule found within the search budget.', 'small muted'));
    if (report.entries.some(entry => entry.clearance === 'unknown')) {
      summary.append(element('p', 'Some skyline clearance is unverified.', 'small muted'));
    }
    if (input.weather) {
      summary.append(element('p','Applied site-wide forecast preferences. Hours with missing or uncertain forecast evidence are excluded. Review Weather outlook for reasons.','small'));
    }
    if (report.proposal) overview.append(inspect(input.draft, report.proposal));
    const entries = report.entries.filter(entry => report.changed.includes(entry.entry_id) || entry.shortfall_ms);
    if (entries.length) {
      const changes = element('details', '', 'smart-changes');
      changes.open = entries.some(entry => entry.shortfall_ms);
      changes.append(element('summary', 'Window changes and goal shortfalls (' + entries.length + ')'));
      const list = element('ul');
      for (const entry of entries) {
        const time = values => values ? exactRange(values.map(Date.parse)) : 'Unscheduled';
        const row = element('li');
        row.append(element('strong', targetName(entry.entry_id)));
        row.append(element('p', time(entry.previous) + ' → ' + time(entry.proposed)));
        if (entry.shortfall_ms) {
          const why = entry.reasons.map(reason => reasons[reason]).filter(Boolean).join(' · ');
          row.append(element('p', duration(entry.shortfall_ms) + ' short of goal' + (why ? ' · ' + why : ''), 'smart-constraint'));
          if (entry.tradeoff?.requires_replanning.length) {
            const candidate = entry.tradeoff;
            row.append(element('p', 'Consider ' + time([candidate.start_utc,candidate.end_utc]) +
              ' for ' + duration(candidate.additional_ms) + ' more. Replan ' +
              candidate.requires_replanning.map(targetName).join(', ') + ' first.', 'small'));
          } else {
            row.append(element('p', entry.fixed ? 'Review the fixed duration.' :
              'Review another observing window or keep the current goal with partial coverage.', 'small'));
          }
        }
        list.append(row);
      }
      changes.append(list);
      content.append(changes);
    }
    if (report.gaps.length) {
      const detail = element('details', '', 'smart-changes');
      detail.append(element('summary', 'Inspect idle intervals'));
      const list = element('ul');
      for (const gap of report.gaps) {
        const why = gap.kind === 'darkness_required' ? 'Outside astronomical darkness' :
          gap.eligible.length ? 'Usable for ' + [...new Set(gap.eligible.map(targetName))].join(', ') :
          input.weather ? 'No selected target meets the geometry and forecast limits' :
          'No selected target meets the visibility constraints';
        list.append(element('li', exactRange([gap.start_utc,gap.end_utc].map(Date.parse)) + ' · ' + why));
      }
      detail.append(list);
      content.append(detail);
    }
  }
  async function open() {
    if (dialog.open) return;
    clear();
    content.replaceChildren();
    apply.hidden = true;
    status.textContent = 'Optimizing the current observing windows…';
    dialog.showModal();
    const job = origin = {};
    try {
      await verify();
      if(origin!==job||!dialog.open)return;
      const input = structuredClone(snapshot());
      pending = input;
      const result = await new Promise((resolve, reject) => {
        settle = resolve;
        worker = new Worker('/smart-worker.js', {type:'module'});
        worker.onmessage = ({data}) => resolve(data);
        worker.onerror = reject;
        worker.postMessage(input);
      });
      if (origin !== job || !dialog.open) return;
      worker.terminate();
      worker = null;
      settle = null;
      if (result.error) throw Error(result.error);
      pending = null;
      handle = bindOptimizationReport(input, result.report);
      handle.check(snapshot());
      render(handle.report, input);
    } catch (error) {
      if (origin !== job || !dialog.open) return;
      if (error.message === 'stale_proposal') stale();
      else {
        clear();
        status.textContent = 'SMART could not evaluate this plan. '+(error instanceof Error?error.message:'Refresh observing windows and try again.');
      }
    }
  }
  return {
    open,
    invalidate() {
      if (!dialog.open || !origin) return;
      if (pending) {
        const latest=snapshot();
        if (latest.externalPending || latest.gesture || !latest.projection ||
            latest.inputs!==pending.inputs || latest.revision!==pending.revision ||
            latest.draftVersion!==pending.draftVersion || latest.windowRevision!==pending.windowRevision) stale();
        return;
      }
      try { handle.check(snapshot()); } catch { stale(); }
    },
  };
}

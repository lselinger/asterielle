// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later

export function installPlanNavigation({hasDraft, saveDraft, discardDraft, reviewDraft}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'desk-dialog plan-navigation';
  dialog.setAttribute('aria-labelledby', 'plan-navigation-title');
  dialog.innerHTML = `
    <h2 id="plan-navigation-title">Save your schedule before leaving?</h2>
    <p>Discarding restores the last saved schedule for this plan.</p>
    <p class="plan-navigation-error warning" role="alert" hidden></p>
    <div class="button-row">
      <button type="button" data-stay autofocus>Stay here</button>
      <button type="button" data-discard>Discard changes</button>
      <button type="button" data-save class="primary-action">Save and continue</button>
      <button type="button" data-review hidden>Review acquisition windows</button>
    </div>`;
  document.body.append(dialog);
  const stay = dialog.querySelector('[data-stay]');
  const discard = dialog.querySelector('[data-discard]');
  const save = dialog.querySelector('[data-save]');
  const review = dialog.querySelector('[data-review]');
  const error = dialog.querySelector('[role=alert]');
  let continuation, origin, busy = false;

  function close(restoreFocus = true) {
    dialog.close();
    continuation = null;
    if (restoreFocus && origin?.isConnected) origin.focus({preventScroll:true});
  }

  function guard(next) {
    if (!hasDraft()) return next();
    if (dialog.open) return;
    continuation = next;
    origin = document.activeElement;
    error.hidden = true;
    review.hidden = true;
    dialog.showModal();
    stay.focus();
  }

  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    if (!busy) close();
  });
  stay.onclick = () => close();
  discard.onclick = () => {
    const next = continuation;
    discardDraft();
    close(false);
    next?.();
  };
  save.onclick = async () => {
    if (busy) return;
    busy = true;
    save.disabled = stay.disabled = discard.disabled = review.disabled = true;
    save.textContent = 'Saving…';
    error.hidden = true;
    try {
      const result = await saveDraft();
      if (result.ok) {
        const next = continuation;
        close(false);
        next?.();
      } else {
        error.textContent = result.message;
        error.hidden = false;
        review.hidden = !result.review;
      }
    } catch {
      error.textContent = 'Could not save the schedule. Your draft is still here.';
      error.hidden = false;
    } finally {
      save.textContent = 'Save and continue';
      save.disabled = stay.disabled = discard.disabled = review.disabled = false;
      busy = false;
      if (dialog.open) (review.hidden ? save : review).focus();
    }
  };
  review.onclick = () => {
    close(false);
    reviewDraft();
  };

  const abandonsPage = url => url.pathname !== location.pathname || url.search !== location.search;
  // Guard ordinary links before document navigation starts. The Navigation
  // API also covers programmatic navigation and cancelable history traversal.
  document.addEventListener('click', event => {
    const link = event.target.closest?.('a[href]');
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey || link.download || (link.target && link.target !== '_self')) return;
    const url = new URL(link.href);
    if (!hasDraft() || url.origin !== location.origin || !abandonsPage(url)) return;
    event.preventDefault();
    guard(() => location.assign(url.href));
  }, true);

  window.navigation?.addEventListener('navigate', event => {
    const url = new URL(event.destination.url);
    if (!hasDraft() || !event.cancelable || url.origin !== location.origin ||
        !abandonsPage(url) || event.downloadRequest != null || event.formData) return;
    event.preventDefault();
    const historyKey = event.navigationType === 'traverse' && event.destination.key;
    guard(() => historyKey ? navigation.traverseTo(historyKey) : location.assign(url.href));
  });
  return guard;
}

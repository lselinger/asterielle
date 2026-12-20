// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later

export function paintStorage(root, storage, exposure = undefined, {compact = false, equipment = false} = {}) {
  if (!root) return;
  const size = bytes => bytes >= 1024**3 ? `${(bytes/1024**3).toFixed(1)} GiB` : `${(bytes/1024**2).toFixed(0)} MiB`;
  root.classList.add('storage-capacities');
  root.style.display = 'grid';
  root.style.gap = '.55rem';
  root.style.width = '100%';
  const expanded = new Set([...root.querySelectorAll('details[data-volume][open]')].map(node=>node.dataset.volume));
  const focused = document.activeElement?.closest('details[data-volume]');
  const focusedVolume = focused && root.contains(focused) ? focused.dataset.volume : null;
  const rows = [];
  const now = Date.now();
  const capacity = entry => {
    const reserved = entry.reserved_bytes ?? 0;
    const usable = Math.max(1, entry.total_bytes-reserved);
    return {reserved, usable, ratio: Math.max(0,Math.min(1,entry.available_bytes/usable))};
  };
  const describe = entry => {
    return [`${size(entry.available_bytes)} available`, `${size(entry.used_bytes)} used`,
      `${size(entry.total_bytes)} total`].join(' · ');
  };
  for (const [key, label] of (equipment ? [['telescope','Telescope storage'], ['observatory','Observatory storage']] :
    [['observatory','Observatory storage'], ['telescope','Telescope image share']])) {
    const entry = storage?.[key];
    const age = now - Date.parse(entry?.observed_at);
    const current = entry?.state === 'available' && age >= -5000 && age < 1000*entry.fresh_for_seconds && entry.total_bytes > 0;
    if (key === 'telescope' && !current) continue;
    const section = document.createElement('div');
    const heading = document.createElement('strong');
    heading.textContent = !equipment && key === 'observatory' && current && entry.hostname ? label + ' · ' + entry.hostname : label;
    const detail = document.createElement('small');
    detail.style.display = 'block';
    section.append(heading, detail);
    if (current) {
      detail.textContent = equipment
        ? [entry.hostname, `${size(entry.available_bytes)} available of ${size(entry.total_bytes)}`].filter(Boolean).join(' · ')
        : describe(entry);
      const {ratio} = capacity(entry);
      const gauge = document.createElement('meter');
      gauge.max = 1;
      gauge.low = equipment ? .03 : .90;
      gauge.high = equipment ? .10 : .97;
      gauge.optimum = equipment ? 1 : 0;
      gauge.value = equipment ? ratio : 1-ratio;
      gauge.setAttribute('aria-label',label+(equipment?' usable capacity available':' usable capacity used'));
      gauge.style.display = 'block';
      gauge.style.width = '100%';
      gauge.style.height = compact ? '.65rem' : '.95rem';
      if (equipment) section.insertBefore(gauge, detail);
      else section.append(gauge);
      if (!compact && entry.products) {
        const products = document.createElement('small');
        products.style.display = 'block';
        products.textContent = 'Scientific products volume · '+describe(entry.products);
        section.append(products);
      }
      const remainingRatio = Math.min(ratio, entry.products ? capacity(entry.products).ratio : 1);
      if (entry.low || remainingRatio < .10 || !compact && Number.isInteger(entry.remaining_frames) && (exposure===undefined||exposure===entry.exposure_seconds)) {
        const status = document.createElement('small');
        status.style.display = 'block';
        status.textContent = entry.low ? 'Free space before acquiring. The capture or scientific product destination lacks the required available space.' :
          remainingRatio < .10 ? 'Low available storage. Check space before starting a long observation.' :
          `About ${entry.remaining_frames.toLocaleString()} more ${entry.exposure_seconds} s exposures at the latest measured frame size. Space is checked again at acquisition.`;
        section.append(status);
      }
      if (key === 'observatory' && !compact && Number.isFinite(entry.finalization_allowance_bytes)) {
        const allowance = document.createElement('small');
        allowance.style.display = 'block';
        allowance.textContent = 'Camera integration finalization allowance · ' + size(entry.finalization_allowance_bytes) +
          '. Actual requirements depend on the image and destination.';
        section.append(allowance);
      }
      if (key === 'observatory') {
        const technical = document.createElement('details');
        technical.dataset.volume = key;
        technical.open = expanded.has(key);
        technical.style.overflowWrap = 'anywhere';
        const summary = document.createElement('summary');
        summary.textContent = 'Storage technical details';
        technical.append(summary);
        for (const [volume, prefix] of [[entry, ''], [entry.products, 'Scientific products · ']]) {
          if (!volume) continue;
          const values = [
            ['Device', volume.device], ['Mount point', volume.mount_point],
            ['Capture directory', volume.observation_directory],
            ['Reserved by the filesystem', volume.reserved_bytes ? size(volume.reserved_bytes) : null],
          ];
          for (const [name, value] of values) {
            if (!value) continue;
            const line = document.createElement('small');
            line.style.display = 'block';
            line.textContent = prefix + name + ' · ' + value;
            technical.append(line);
          }
        }
        if (technical.childElementCount > 1) section.append(technical);
      }
    } else {
      detail.textContent = entry?.state === 'stale' || entry?.state === 'available' ?
        'Reading expired' : 'Capture destination unavailable';
    }
    rows.push(section);
  }
  root.replaceChildren(...rows);
  if (focusedVolume) root.querySelector(`details[data-volume="${focusedVolume}"] summary`)?.focus({preventScroll:true});
}

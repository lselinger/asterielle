// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Keep a decoded frame visible until its successor is ready. */
export function stablePreview(image, onDisplay = () => {}) {
  let wanted = null, shown = null, generation = 0;
  return {
    show(url) {
      if (!url || url === wanted || url === shown) return;
      wanted = url;
      const token = ++generation, candidate = new Image();
      candidate.src = url;
      candidate.decode().then(() => {
        if (token !== generation || wanted !== url) return;
        image.src = url;
        shown = url;
        image.hidden = false;
        onDisplay();
      }).catch(() => {
        if (token === generation) wanted = null;
      });
    },
    clear() {
      generation++;
      wanted = shown = null;
      image.removeAttribute('src');
      image.hidden = true;
    },
  };
}

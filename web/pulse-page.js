// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {mountPulse} from '/pulse.js';

const instrument = mountPulse(document.getElementById('pulse-surface'), {detached:true});
window.addEventListener('pagehide', event => { if (!event.persisted) instrument.close(); });

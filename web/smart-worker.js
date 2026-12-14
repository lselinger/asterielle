// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {previewOptimization} from '/smart-optimize.js';

self.onmessage = ({data}) => {
  try {
    self.postMessage({report: previewOptimization(data).report});
  } catch (error) {
    self.postMessage({error: error.message});
  }
};

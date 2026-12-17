// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later

export function initialFramingPhoto(source, {project, detachedDraft, reference}) {
  if (project && !detachedDraft) return reference ?? null;
  return typeof source === 'string' && source.startsWith('personal:') ? source.slice(9) : null;
}

export function framingSaveMessage(error) {
  if (error.status && error.status < 500) return error.message;
  return 'The save could not be confirmed. Your draft is still here. Check Saved compositions in another tab before trying again.';
}

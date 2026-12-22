# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Estimates used for physical programme review, never acquisition evidence."""
from math import ceil, floor


def frame_cycle(seconds, *, deferred=False):
    """Seven seconds rounds up the observed normal 10 s S30 Pro cadence.

    Use eight seconds as the conservative planning default when the recipe
    lacks a matched normal Observe measurement (#17).
    """
    return seconds + (7 if seconds == 10 and not deferred else 8)


def wall_budget(integration, seconds, *, deferred=False):
    frames = ceil(integration / seconds)
    return 60 * ceil(frames * frame_cycle(seconds, deferred=deferred) / 60)


def integration_capacity(wall, seconds, *, deferred=False):
    return floor(wall / frame_cycle(seconds, deferred=deferred)) * seconds

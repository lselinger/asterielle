# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Canonical public identity. Compatibility identifiers live with their protocols."""

NAME = 'Asterielle'
ID = 'asterielle'
TAGLINE = 'Beyond Light & Sky'
DESCRIPTION = 'Open Observatory & Telescope Control'
PHILOSOPHY = 'Unpack. Launch. Observe.'
MAINTAINER = 'Lonny Selinger'
MILESTONE = 'v0.1.0-alpha.1.2.1'


def identity():
    return dict(id=ID, name=NAME, tagline=TAGLINE, description=DESCRIPTION,
                philosophy=PHILOSOPHY, maintainer=MAINTAINER, planned_milestone=MILESTONE)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Canonical public identity. Compatibility identifiers live with their protocols."""

from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess

NAME = 'Asterielle'
ID = 'asterielle'
TAGLINE = 'Beyond Light & Sky'
DESCRIPTION = 'Open Observatory & Telescope Control'
PHILOSOPHY = 'Unpack. Launch. Observe.'
MAINTAINER = 'Lonny Selinger'
MILESTONE = 'v0.1.0-alpha.1.2.2'


@lru_cache(maxsize=1)
def build_metadata():
    root = Path(__file__).resolve().parents[1]
    manifest = root / 'portable-release.json'
    try:
        raw = json.loads(manifest.read_text())
        revision = raw.get('release')
        version = raw.get('version')
        if isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{7,40}', revision):
            if isinstance(version, str) and re.fullmatch(r'v[0-9]+(?:\.[0-9]+){2}(?:-[0-9A-Za-z.-]+)?', version):
                return version, revision, version
            return MILESTONE, revision, f'{MILESTONE} dev ({revision[:12]})'
    except (OSError, ValueError, AttributeError):
        pass
    revision = os.environ.get('ASTERIELLE_BUILD', '')
    if not re.fullmatch(r'[0-9a-f]{7,40}', revision) and (root / '.git').exists():
        try:
            result = subprocess.run(
                ['git', 'rev-parse', '--short=12', 'HEAD'], cwd=root, text=True,
                capture_output=True, check=True, timeout=2,
            )
            revision = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    if re.fullmatch(r'[0-9a-f]{7,40}', revision):
        return MILESTONE, revision, f'{MILESTONE} dev ({revision[:12]})'
    return MILESTONE, None, f'{MILESTONE} source'


def identity():
    version, revision, version_label = build_metadata()
    return dict(id=ID, name=NAME, tagline=TAGLINE, description=DESCRIPTION,
                philosophy=PHILOSOPHY, maintainer=MAINTAINER, planned_milestone=MILESTONE,
                version=version, revision=revision, version_label=version_label)

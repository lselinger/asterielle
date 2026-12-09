# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Original offline construction profiles; no live compatibility grants."""
from dataclasses import dataclass
from enum import Enum


class ProfileID(str, Enum):
    UNKNOWN = 'unknown'
    BARE = 'bare-status'
    VERIFY = 'verify-status'
    INTRO = 'intro-verify-status'
    AUTH = 'authentication-required'


@dataclass(frozen=True)
class Candidate:
    id: ProfileID
    constructible: bool
    introduction: bool = False
    verify_marker: bool = False
    authentication: bool = False
    live_qualified: bool = False


def candidate(profile_id):
    if type(profile_id) is not ProfileID:
        raise ValueError('Explicit profile ID required')
    return {
        ProfileID.UNKNOWN: Candidate(ProfileID.UNKNOWN, False),
        ProfileID.BARE: Candidate(ProfileID.BARE, True),
        ProfileID.VERIFY: Candidate(ProfileID.VERIFY, True, verify_marker=True),
        ProfileID.INTRO: Candidate(ProfileID.INTRO, True, introduction=True, verify_marker=True),
        ProfileID.AUTH: Candidate(ProfileID.AUTH, False, authentication=True),
    }[profile_id]

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Original offline construction profiles; no live compatibility grants."""
from dataclasses import dataclass
from enum import Enum
import json
from .status_request import encode_status_request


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


def status_frame(profile_id, request_id=1):
    profile = candidate(profile_id)
    bare = encode_status_request(request_id)  # Retain existing ID validation/encoding.
    if not profile.constructible:
        raise ValueError('Profile cannot construct requests')
    if not profile.verify_marker:
        return bare
    return json.dumps({'id': request_id, 'method': 'get_device_state', 'params': ['verify']},
                      separators=(',', ':'), allow_nan=False).encode('ascii') + b'\r\n'


def introduction_frame(profile_id):
    if not candidate(profile_id).introduction:
        raise ValueError('No introduction in selected profile')
    # Local ALP behavioral evidence; not an approved discovery or ownership action.
    return b'{"id": 1, "method": "scan_iscope", "params": ""}'

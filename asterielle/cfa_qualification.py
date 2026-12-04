# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit hash-scoped evidence for a missing stored-array CFA convention.

This is never an automatic camera default. The caller must supply measured phase
comparisons against an identified independent RGB reference. Original bytes stay
unchanged. Calibration authority is not inferred from this colour qualification.
"""
from dataclasses import dataclass,replace
import hashlib
import json
import math
import re
from .scientific import cfa_layout
from .stacking import ProcessingError


def saved_session_qualification(value):
    """Explicit recorded evidence attachment, never a model-derived default."""
    if (type(value) is not dict or set(value)!={'version','profile','pattern','input_sha256','reference_sha256','comparisons'}
            or type(value['version']) is not int or value['version']!=1 or value['profile']!='saved-affine-v3'
            or type(value['input_sha256']) is not list or not 1<=len(value['input_sha256'])<=32
            or any(type(h) is not str for h in value['input_sha256'])
            or len(set(value['input_sha256']))!=len(value['input_sha256'])
            or type(value['comparisons']) is not list or not 1<=len(value['comparisons'])<=6
            or any(type(c) is not dict or set(c)!={'input_sha256','stars','scores'} or type(c['stars']) is not int
                   or not 20<=c['stars']<=1000000 or type(c['scores']) is not dict for c in value['comparisons'])):
        raise ProcessingError('Bounded recorded saved-frame qualification required')
    return StoredCfaQualification(value['pattern'],frozenset(value['input_sha256']),value['reference_sha256'],tuple(value['comparisons']))


@dataclass(frozen=True)
class StoredCfaQualification:
    pattern: str
    input_sha256: frozenset
    reference_sha256: str
    comparisons: tuple

    def __post_init__(self):
        patterns=('RGGB','BGGR','GRBG','GBRG')
        if self.pattern not in patterns or not 1<=len(self.input_sha256)<=4096:raise ProcessingError('Bounded CFA qualification scope required')
        for value in (*self.input_sha256,self.reference_sha256):
            if type(value) is not str or not re.fullmatch('[0-9a-f]{64}',value):raise ProcessingError('Exact FITS hashes required for CFA qualification')
        if not self.comparisons:raise ProcessingError('Measured independent phase comparison required')
        for comparison in self.comparisons:
            if comparison.get('input_sha256') not in self.input_sha256 or comparison.get('stars',0)<20:raise ProcessingError('CFA comparison requires twenty measured unsaturated stars in scope')
            scores=comparison.get('scores',{})
            if set(scores)!=set(patterns) or any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in scores.values()):raise ProcessingError('Four finite CFA candidate scores required')
            chosen=scores[self.pattern];other=min(v for k,v in scores.items() if k!=self.pattern)
            if chosen>=.25 or chosen*2>=other:raise ProcessingError('Stored CFA phase is not sufficiently distinguished from alternatives')

    def summary(self):
        scope=hashlib.sha256(''.join(sorted(self.input_sha256)).encode()).hexdigest()
        value=dict(method='independent-reference stellar chromatic log-ratio comparison',stored_pattern=self.pattern,
                   reference_sha256=self.reference_sha256,scope_sha256=scope,scope_files=len(self.input_sha256),
                   comparisons=list(self.comparisons),physical_sky_orientation='not inferred',calibration_qualified=False)
        value['evidence_sha256']=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        return value

    def resolve(self,sensor):
        if sensor.sha256 not in self.input_sha256:raise ProcessingError('CFA qualification does not cover this exact original')
        if sensor.cfa['state']=='verified':
            if sensor.cfa['pattern']!=self.pattern:raise ProcessingError('Verified stored phase contradicts the dataset CFA evidence')
            return sensor
        if (sensor.cfa.get('reason')!='Stored CFA orientation is not established' or sensor.metadata['BAYERPAT']!=self.pattern
                or sensor.metadata['ROWORDER'] is not None or sensor.metadata['CFAORIG'] is not None):
            raise ProcessingError('Dataset CFA evidence cannot override contradictory or different metadata')
        layout=cfa_layout(dict(sensor.metadata,CFAORIG='STORED'),sensor.pixels.shape)
        if layout['state']!='verified':raise ProcessingError('Qualified stored CFA phase is still unsupported')
        layout.update(row_order='qualified stored array X/Y',reason='Stored phase established by hash-scoped independent-reference evidence',
                      qualification='hash-scoped independent-reference agreement',evidence_sha256=self.summary()['evidence_sha256'])
        return replace(sensor,cfa=layout)

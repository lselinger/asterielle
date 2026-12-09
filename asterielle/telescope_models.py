# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Model labels only, not firmware identification or a specification database.

Names follow project feature-compatibility research; capabilities require device evidence.
Art slots deliberately contain no product artwork and are independent of themes.
"""
from types import MappingProxyType

MODELS=MappingProxyType({
    's30':MappingProxyType({'name':'Seestar S30','art_slot':'seestar-s30','artwork':None}),
    's30-plus':MappingProxyType({'name':'Seestar S30 Plus','art_slot':'seestar-s30-plus','artwork':None}),
    's30-pro':MappingProxyType({'name':'Seestar S30 Pro','art_slot':'seestar-s30-pro','artwork':None}),
    's50':MappingProxyType({'name':'Seestar S50','art_slot':'seestar-s50','artwork':None}),
    's50-pro':MappingProxyType({'name':'Seestar S50 Pro','art_slot':'seestar-s50-pro','artwork':None}),
})


def models():return [{'key':key,**value,'provenance':'Project model-name registry; no specifications inferred'} for key,value in MODELS.items()]

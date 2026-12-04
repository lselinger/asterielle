# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded package-owned artwork composition; no network or user configuration.

Missing files never enter emitted CSS. Material fallbacks do not pretend to be
the future orbital/starship/Martian artwork. Existing imagery is not modified.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

THEMES=('deep-space','mission-control','starship','red-night-vision')
SURFACES=('main','header','sidebar')
VIEWS=('desktop','tablet','mobile')
SIZES=('cover','contain','auto 100%','100% auto')
HISTORICAL='/visual/observatory-sky.webp'
MAX_ASSET=1536*1024
OVERLAYS={
 'historical-main':'linear-gradient(90deg,#020611a0,#02061128 48%,#02061170),linear-gradient(180deg,#02061170,#02061118 45%,#020611e8 92%)',
 'historical-header':'linear-gradient(90deg,#020b16e8,#04112038 50%,#020b16ce)',
 'historical-sidebar':'linear-gradient(#030b16f5 40%,#030b1666)',
 'material-main':'linear-gradient(135deg,color-mix(in srgb,var(--bg) 76%,transparent),color-mix(in srgb,var(--bg) 92%,transparent))',
 'material-header':'linear-gradient(100deg,color-mix(in srgb,var(--surface) 88%,transparent),color-mix(in srgb,var(--bg) 45%,transparent))',
 'material-sidebar':'linear-gradient(var(--surface),color-mix(in srgb,var(--bg) 80%,transparent))',
 'night-main':'linear-gradient(#080103e8,#080103de)',
 'night-header':'linear-gradient(#100306dd,#080103e8)',
 'night-sidebar':'linear-gradient(#100306ee,#080103f5)',
 'mission-control-main':'linear-gradient(90deg,#01091380,#02071122 55%,#01071355)',
 'mission-control-header':'linear-gradient(90deg,#05101ddd,#07162c70 58%,#050e1dc9)',
 'mission-control-sidebar':'linear-gradient(180deg,#030b17b0,#030c18d0 75%,#010611ed)',
 'starship-main':'linear-gradient(100deg,#010b1280,#020b1128 55%,#02121855)',
 'starship-header':'linear-gradient(90deg,#04171cd9,#07232968 60%,#081a20d9)',
 'starship-sidebar':'linear-gradient(180deg,#03151caf,#031217cc 70%,#01080fed)',
 'martian-main':'linear-gradient(90deg,#100e0d38,#100e0dc2 28%,#100e0de0 61%,#100e0d70)',
 'martian-header':'linear-gradient(100deg,#281015c2,#210e12a3 58%,#190d10d9)',
 'martian-sidebar':'linear-gradient(180deg,#2c1115a8,#1d0f12bb 50%,#140d0ee8)',
}


def local_path(value):
    if value is None:return None
    if type(value) is not str or len(value)>180 or not re.fullmatch(r'/visual/[a-z0-9/_-]+\.(?:webp|png|jpg|jpeg)',value) or any(p in ('','..','.') for p in value[1:].split('/')):
        raise ValueError('Only package-local decorative raster paths are supported')
    return value


def validate(value):
    if (type(value) is not dict or type(value.get('schema_version')) is not int or value['schema_version']!=1 or
            type(value.get('themes')) is not dict or set(value['themes'])!=set(THEMES)):raise ValueError('Four-theme artwork manifest required')
    for theme in value['themes'].values():
        if (type(theme) is not dict or set(theme)!={'environment','status','slots'} or
                type(theme['environment']) is not str or not re.fullmatch('[a-z0-9-]{1,80}',theme['environment']) or
                theme['status'] not in ('historical-restored','awaiting-human-artwork','supplied') or type(theme['slots']) is not dict or set(theme['slots'])!=set(SURFACES)):
            raise ValueError('Coordinated environment and three explicit artwork slots required')
        for slot in theme['slots'].values():
            if type(slot) is not dict or set(slot)!={'asset','fallback_asset','overlay',*VIEWS} or slot['overlay'] not in OVERLAYS:raise ValueError('Named artwork overlay required')
            local_path(slot['asset']);local_path(slot['fallback_asset'])
            for viewport in VIEWS:
                crop=slot[viewport]
                if (type(crop) is not dict or set(crop)!={'position','size'} or crop['size'] not in SIZES or
                        type(crop['position']) is not list or len(crop['position'])!=2 or
                        any(type(n) not in (int,float) or not 0<=n<=100 for n in crop['position'])):raise ValueError('Bounded responsive artwork crop required')
    return deepcopy(value)


def _asset(root,uri):
    if uri is None:return None
    path=root/uri[1:]
    try:
        if ((root/'visual').is_symlink() or path.is_symlink() or not path.resolve().is_relative_to((root/'visual').resolve())
                or not path.resolve().is_relative_to(root.resolve()) or not path.is_file() or not 12<=path.stat().st_size<=MAX_ASSET):return None
        with path.open('rb') as stream:data=stream.read(MAX_ASSET+1)
        if len(data)>MAX_ASSET:return None
        suffix=path.suffix
        if not (suffix=='.webp' and data[:4]==b'RIFF' and data[8:12]==b'WEBP' or suffix=='.png' and data[:8]==b'\x89PNG\r\n\x1a\n' or suffix in ('.jpg','.jpeg') and data[:3]==b'\xff\xd8\xff'):return None
        return dict(uri=uri,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data),content_type='image/webp' if suffix=='.webp' else 'image/png' if suffix=='.png' else 'image/jpeg')
    except OSError:return None


def build(root):
    root=Path(root);problem=None
    try:
        path=root/'theme-environments.json'
        if path.stat().st_size>32768:raise ValueError('Manifest exceeds its package limit')
        from .device_registry import _unique
        manifest=validate(json.loads(path.read_text(),object_pairs_hook=_unique))
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        # Deliberate image-free fallback, never a broken URL or generated scene.
        manifest=dict(themes={key:dict(environment='material-fallback',status='awaiting-human-artwork',slots={surface:dict(asset=None,fallback_asset=None,overlay=('night-' if key=='red-night-vision' else 'material-')+surface,**{v:dict(position=[50,50],size='cover') for v in VIEWS}) for surface in SURFACES}) for key in THEMES})
        problem='Artwork configuration unavailable; existing material surfaces retained'
    assets={};states={};rules=[]
    for key,theme in manifest['themes'].items():
        slots={};theme_bytes=0;seen=set()
        for surface,slot in theme['slots'].items():
            selected=None
            for candidate in dict.fromkeys([slot['asset'],slot['fallback_asset']]):
                image=assets.get(candidate) or _asset(root,candidate)
                if image and (candidate in seen or theme_bytes+image['bytes']<=2*1024*1024):
                    selected=image;assets[candidate]=image
                    if candidate not in seen:theme_bytes+=image['bytes'];seen.add(candidate)
                    break
            slots[surface]=dict(requested=slot['asset'],selected=selected['uri'] if selected else None,
                state='available' if selected and selected['uri']==slot['asset'] else 'fallback' if selected else 'pending' if slot['asset'] is None else 'unavailable',
                overlay=slot['overlay'],**{v:slot[v] for v in VIEWS})
        complete=all(slot['state']=='available' for slot in slots.values())
        status=theme['status'] if complete else 'awaiting-human-artwork' if all(slot['requested'] is None for slot in slots.values()) else 'partial-or-fallback'
        states[key]=dict(environment=theme['environment'],status=status,declared_status=theme['status'],slots=slots,unique_artwork_bytes=theme_bytes)
        for viewport in VIEWS:
            values=[]
            for surface,slot in slots.items():
                image=f'url("{slot["selected"]}")' if slot['selected'] else 'none';crop=slot[viewport]
                values.extend([f'--environment-{surface}-image:{image}',f'--environment-{surface}-overlay:{OVERLAYS[slot["overlay"]]}',
                    f'--environment-{surface}-position:{crop["position"][0]}% {crop["position"][1]}%',f'--environment-{surface}-size:{crop["size"]}'])
            # Existing decorative hero uses the same selected main artwork.
            values.append('--console-scene:'+(f'url("{slots["main"]["selected"]}")' if slots['main']['selected'] else 'none'))
            rule=f':root[data-theme="{key}"]'+'{'+ ';'.join(values)+'}'
            rules.append(rule if viewport=='desktop' else f'@media(max-width:{1100 if viewport=="tablet" else 600}px)'+'{'+rule+'}')
    return dict(css=('\n'.join(rules)+'\n').encode(),assets=assets,metadata=dict(schema_version=1,problem=problem,themes=states))

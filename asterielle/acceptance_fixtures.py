# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Small deterministic SYNTHETIC acceptance inputs; never sky or sensor evidence."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
import re

NAMES={*(f'synthetic-grbg-light-{i:02}.fits' for i in range(1,5)),
       'synthetic-unknown-cfa-light.fits','synthetic-master-dark.fits','synthetic-master-flat.fits',
       'synthetic-master-dark-flat.fits','synthetic-master-bias.fits','synthetic-defect-map.fits',
       'incompatible-dark-gain.fits','invalid-light.fits','invalid-plan.json'}


def create(directory):
    from .stacking import libraries
    from .synthetic_sky import raster
    np,fits=libraries();directory=Path(directory)
    if directory.is_symlink():raise ValueError('Real acceptance fixture directory required')
    # Repeated requests validate existing inputs, never overwrite test/user files.
    manifest=directory/'manifest.json'
    if manifest.is_symlink():raise ValueError('Fixture manifest must not be a symlink')
    if manifest.exists():
        if manifest.stat().st_size>16384:raise ValueError('Fixture manifest exceeds its limit')
        value=json.loads(manifest.read_text())
        if (type(value) is not dict or value.get('kind')!='synthetic-clean-slate-v1' or
                type(value.get('sha256')) is not dict or set(value['sha256'])!=NAMES or
                any(type(v) is not str or not re.fullmatch('[0-9a-f]{64}',v) for v in value['sha256'].values())):
            raise ValueError('Existing fixtures are not this generator output')
        for name,digest in value['sha256'].items():
            if Path(name).name!=name or (directory/name).is_symlink() or hashlib.sha256((directory/name).read_bytes()).hexdigest()!=digest:raise ValueError('Fixture modified; original retained. Create another profile for fresh fixtures')
        return value
    common=dict(CAMNUM=0,INSTRUME='SYNTHETIC acceptance camera',SENSORID='acceptance-fixture',ORIGSRC='SYNTHETIC',
        BUNIT='ADU',LINEAR=True,ROWORDER='TOP-DOWN',BAYERPAT='GRBG',CFAORIG='STORED',XBINNING=1,YBINNING=1,
        XORGSUBF=0,YORGSUBF=0,GAIN=20,OFFSET=100,READMODE=0,EXPTIME=10.,REQEXPT=10.,
        FILTER='synthetic-clear',OPTICID='acceptance-fixture',**{'CCD-TEMP':-10.})
    files={};shape=(160,192)
    def emit(name,pixels,role='light',**changes):
        meta=dict(common);meta.update(changes)
        if role!='light':meta.update(IMAGETYP=role.upper().replace('_',' '),MASTER=True,NCOMBINE=5,BIASSUB=False,DARKSUB=False,FLATCOR=False,CALSTAT='RAW')
        else:meta['IMAGETYP']='Light'
        data=np.rint(pixels).astype(np.uint16) if role=='light' else np.asarray(pixels,dtype=np.float32)
        hdu=fits.PrimaryHDU(data,fits.Header({key:v for key,v in meta.items() if v is not None}))
        hdu.add_checksum(when='OpenSeestar SYNTHETIC acceptance fixture v1');stream=BytesIO();hdu.writeto(stream);files[name]=stream.getvalue()
    for index in range(1,5):
        signal=raster(index,shape=shape).astype(float)-900
        rgb=np.stack([signal*2+600,signal+300,signal*.5+150])+100
        plane=np.empty(shape)
        for y,row in enumerate(('GR','BG')):
            for x,channel in enumerate(row):plane[y::2,x::2]=rgb['RGB'.index(channel),y::2,x::2]
        emit(f'synthetic-grbg-light-{index:02}.fits',plane)
        if index==1:emit('synthetic-unknown-cfa-light.fits',plane,BAYERPAT=None,CFAORIG=None)
    emit('synthetic-master-dark.fits',np.full(shape,100),role='dark')
    emit('synthetic-master-flat.fits',np.full(shape,1010),role='flat',EXPTIME=2.,REQEXPT=2.)
    emit('synthetic-master-dark-flat.fits',np.full(shape,10),role='dark_flat',EXPTIME=2.,REQEXPT=2.)
    emit('synthetic-master-bias.fits',np.full(shape,10),role='bias',EXPTIME=0.,REQEXPT=0.)
    mask=np.zeros(shape);mask[5,5]=1
    emit('synthetic-defect-map.fits',mask,role='bad_pixel_map')
    emit('incompatible-dark-gain.fits',np.full(shape,100),role='dark',GAIN=21)
    files['invalid-light.fits']=b'This is an intentionally invalid acceptance-test input.\n'
    files['invalid-plan.json']=b'{"schema_version":999,"test":"intentional invalid import"}\n'
    # Check the whole destination set before writing. Exclusive creation is final authority.
    if any((directory/name).exists() or (directory/name).is_symlink() for name in files):raise ValueError('Existing fixture files retained; use a new profile')
    for name,data in files.items():
        with (directory/name).open('xb') as stream:stream.write(data)
    value=dict(kind='synthetic-clean-slate-v1',source='Generated test pixels, NOT S30 Pro observations or real calibration masters',
        shape=list(shape),cfa='GRBG',exposure=10,gain=20,sha256={name:hashlib.sha256(data).hexdigest() for name,data in files.items()})
    with manifest.open('x') as stream:json.dump(value,stream,indent=2);stream.write('\n')
    return value

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Non-generative raw calibration and CFA reconstruction, NumPy/Astropy only.

All arithmetic is linear float64. No sample clipping, dark scaling, white balance,
deconvolution, content reconstruction or automatic sky-pixel rejection occurs.
"""
from dataclasses import dataclass, replace
from io import BytesIO
import hashlib
import json
import math

from .stacking import libraries, ProcessingError, MAX_PIXELS

MAX_INPUT_BYTES=40*1024*1024
ROLES=('light','dark','flat','bias','dark_flat','bad_pixel_map')
DEFAULT_RECIPE=dict(version=2,colour='auto',debayer='bilinear',weighting='uniform',black_level='preserve',
                    calibration=dict(dark=None,flat=None,bias=None,dark_flat=None,bad_pixel_map=None))


def recipe(value=None):
    from copy import deepcopy
    import re
    if value is None:return deepcopy(DEFAULT_RECIPE)
    if type(value) is not dict or set(value)!=set(DEFAULT_RECIPE):raise ProcessingError('Exact scientific recipe fields required')
    if (value['version']!=2 or type(value['version']) is not int or value['colour'] not in ('auto','rgb','scalar','superpixel')
            or value['debayer']!='bilinear' or value['weighting'] not in ('uniform','noise') or value['black_level'] not in ('preserve','metadata')):
        raise ProcessingError('Unsupported scientific processing recipe')
    cal=value['calibration']
    if type(cal) is not dict or set(cal)!=set(DEFAULT_RECIPE['calibration']):raise ProcessingError('Exact calibration roles required')
    for key,identifier in cal.items():
        if identifier is not None and (type(identifier) is not str or not re.fullmatch('[0-9a-f]{32}',identifier)):
            raise ProcessingError('Calibration uses immutable imported-input identities')
    if cal['dark'] and cal['bias'] and (not cal['flat'] or cal['dark_flat']):raise ProcessingError('Bias alongside raw dark is permitted only to correct a flat')
    if cal['dark_flat'] and not cal['flat']:raise ProcessingError('Dark-flat requires a flat')
    if cal['flat'] and not (cal['bias'] or cal['dark_flat']):raise ProcessingError('A raw flat requires bias or matching dark-flat pedestal removal')
    if value['black_level']=='metadata' and (cal['dark'] or cal['bias']):raise ProcessingError('Black level would be subtracted twice')
    return deepcopy(value)


@dataclass
class Sensor:
    pixels: object
    valid: object
    metadata: dict
    cfa: dict
    sha256: str
    pixel_sha256: str


def cfa_layout(metadata,shape):
    """Resolve physical top-row pattern to stored array phase; never flip data."""
    np,_=libraries()
    pattern=metadata.get('BAYERPAT');alias=metadata.get('CFAPAT')
    unknown=lambda reason:dict(state='unknown',pattern=None,reason=reason)
    if alias and pattern and alias!=pattern:return unknown('Contradictory CFA pattern keywords')
    pattern=pattern or alias
    if not pattern:
        if metadata.get('COLORTYP')=='MONO':return dict(state='mono',pattern=None,reason='FITS explicitly declares monochrome')
        return unknown('CFA layout not recorded; raw scalar path retained')
    if pattern not in ('RGGB','BGGR','GRBG','GBRG'):return unknown('Unsupported CFA pattern')
    if any(metadata.get(key) not in (None,1) for key in ('XBINNING','YBINNING')):return unknown('Binned CFA semantics are not qualified')
    if metadata.get('COLORTYP')=='MONO':return unknown('CFA and monochrome declarations conflict')
    dx,dy=(metadata.get(key) if metadata.get(key) is not None else 0 for key in ('XBAYROFF','YBAYROFF'))
    if any(type(v) is not int or not 0<=v<=65535 for v in (dx,dy)):return unknown('Invalid CFA phase offsets')
    order=metadata.get('ROWORDER')
    stored=metadata.get('CFAORIG')=='STORED' or metadata.get('ORIGIN')=='OpenSeestar'
    if not stored and order not in ('TOP-DOWN','BOTTOM-UP'):return unknown('Stored CFA orientation is not established')
    if order is not None and order not in ('TOP-DOWN','BOTTOM-UP'):return unknown('Unsupported row orientation')
    if not stored and order=='BOTTOM-UP':dy+=shape[0]-1
    tile=np.array(list(pattern)).reshape(2,2)
    effective=''.join(tile[(y+dy)%2,(x+dx)%2] for y in range(2) for x in range(2))
    return dict(state='verified',pattern=effective,declared_pattern=pattern,x_offset=dx%2,y_offset=dy%2,
                row_order=order or 'stored Alpaca X/Y',reason='FITS pattern and stored phase established')


def read_sensor(data,*,role='light'):
    np,fits=libraries()
    if role not in ROLES:raise ProcessingError('Unsupported saved FITS role')
    if (type(data) is not bytes or not 2880<=len(data)<=MAX_INPUT_BYTES or len(data)%2880
            or not data.startswith(b'SIMPLE  ')):raise ProcessingError('Bounded uncompressed FITS input required')
    try:
        with fits.open(BytesIO(data),memmap=False,lazy_load_hdus=False) as hdus:
            hdus.verify('exception')
            if len(hdus)!=1:raise ProcessingError('Input must be one primary raw sensor plane')
            hdu=hdus[0];h=hdu.header;shape=(h.get('NAXIS2'),h.get('NAXIS1'))
            if (h.get('NAXIS')!=2 or any(type(n) is not int or not 16<=n<=8192 for n in shape)
                    or shape[0]*shape[1]>MAX_PIXELS):raise ProcessingError('Unsupported sensor dimensions')
            bits=h.get('BITPIX')
            if role=='light':
                if bits!=16 or h.get('BZERO')!=32768 or h.get('BSCALE',1)!=1:raise ProcessingError('Lights require original unsigned-16 sensor data')
            elif bits not in (8,16,-32,-64) or h.get('BSCALE',1)!=1:
                raise ProcessingError('Unsupported calibration encoding')
            if len(data)<hdu.fileinfo()['datLoc']+shape[0]*shape[1]*abs(bits)//8:raise ProcessingError('Truncated FITS plane')
            if ('CHECKSUM' in h and hdu.verify_checksum()!=1) or ('DATASUM' in h and hdu.verify_datasum()!=1):raise ProcessingError('FITS checksum failed')
            fields=('CAMNUM','INSTRUME','SENSORID','ORIGSRC','ORIGIN','BAYERPAT','CFAPAT','CFAORIG','COLORTYP',
                    'XBAYROFF','YBAYROFF','ROWORDER','XBINNING','YBINNING','XPIXSZ','YPIXSZ','GAIN','OFFSET',
                    'READMODE','EXPTIME','REQEXPT','CCD-TEMP','FILTER','OPTICID','BLACKLEV','BLKLEVEL','BLACKSUB',
                    'SENSORBT','IMAGETYP','MASTER','NCOMBINE','BIASSUB','DARKSUB','FLATCOR','CALSTAT','BUNIT','LINEAR','XORGSUBF','YORGSUBF','DARKNEGL')
            meta={key:h.get(key) for key in fields}
            for key in fields:
                values=[card.value for card in h.cards if card.keyword==key]
                if len(values)>1 and any(v!=values[0] for v in values):
                    if key in ('BAYERPAT','CFAPAT','CFAORIG','ROWORDER','COLORTYP','XBAYROFF','YBAYROFF'):meta['COLORTYP']='CONTRADICTORY';meta['BAYERPAT']='INVALID'
                    else:raise ProcessingError('Contradictory sensor metadata: '+key)
                value=meta[key]
                if value is not None and (type(value) not in (str,int,float,bool) or
                        type(value) is str and (len(value)>128 or not value.isascii()) or
                        type(value) is float and not math.isfinite(value)):raise ProcessingError('Invalid sensor metadata: '+key)
            for key in ('GAIN','OFFSET','EXPTIME','REQEXPT','XPIXSZ','YPIXSZ','CCD-TEMP','BLACKLEV','BLKLEVEL'):
                value=meta[key]
                if value is not None and (type(value) not in (int,float) or not math.isfinite(value)
                        or key!='CCD-TEMP' and value<0 or key in ('EXPTIME','REQEXPT') and value>86400):raise ProcessingError('Invalid numeric sensor metadata: '+key)
            for key in ('CAMNUM','XBINNING','YBINNING','READMODE','SENSORBT','XORGSUBF','YORGSUBF'):
                value=meta[key]
                if value is not None and (type(value) is not int or not 0<=value<=65535 or key in ('XBINNING','YBINNING','SENSORBT') and value<1 or key=='SENSORBT' and value>16):raise ProcessingError('Invalid sensor encoding or geometry: '+key)
            if role=='light' and (meta['BUNIT'] not in (None,'ADU') or any(meta[k] is True for k in ('BIASSUB','DARKSUB','FLATCOR'))):
                raise ProcessingError('Lights must be uncorrected sensor-count planes; incompatible units or prior calibration')
            if role=='light' and (meta['MASTER'] is True or meta['IMAGETYP'] is not None and str(meta['IMAGETYP']).upper() not in ('LIGHT','LIGHT FRAME','OBJECT','SCIENCE')):
                raise ProcessingError('A calibration frame cannot be imported as a light')
            if role!='light':
                declared=str(meta['IMAGETYP'] or '').upper().replace('_',' ').replace('-',' ')
                wanted={'dark':'DARK','flat':'FLAT','bias':'BIAS','dark_flat':'DARK FLAT','bad_pixel_map':'BAD PIXEL MAP'}[role]
                if declared not in (wanted,'MASTER '+wanted):raise ProcessingError('Calibration role does not match IMAGETYP')
                if declared.startswith('MASTER ') and meta['MASTER'] is False:raise ProcessingError('Contradictory master declarations')
                if role!='bad_pixel_map' and (not (meta['MASTER'] is True or declared.startswith('MASTER '))
                        or type(meta['NCOMBINE']) is not int or meta['NCOMBINE']<2):raise ProcessingError('Calibration requires a declared combined master, not an individual frame')
                if role!='bad_pixel_map':
                    if meta['BUNIT']!='ADU':raise ProcessingError('Calibration master requires explicit BUNIT=ADU')
                    if any(meta[k] is True for k in ('BIASSUB','DARKSUB','FLATCOR')) or meta['CALSTAT'] not in (None,'RAW'):
                        raise ProcessingError('Pre-corrected masters are unsupported by this raw-master recipe')
                    if role in ('dark','flat','dark_flat') and meta['BIASSUB'] is not False:raise ProcessingError('Raw master must explicitly declare BIASSUB=false; bias retention cannot be guessed')
                    if role=='bias' and meta['EXPTIME']!=0:raise ProcessingError('Master bias requires measured EXPTIME=0; short darks are not assumed bias')
            raw=np.asarray(hdu.data)
            pixel_hash=hashlib.sha256(raw.astype('<u2' if role=='light' else '<f8',copy=False).tobytes()).hexdigest()
            pixels=np.array(raw,dtype=np.float64,copy=True)
            valid=np.isfinite(pixels)
            if role=='light' and not valid.all():raise ProcessingError('Original light contains undefined sensor samples')
            if role=='bad_pixel_map' and (not valid.all() or not np.isin(pixels,[0,1]).all()):raise ProcessingError('Defect map must contain only 0 (good) and 1 (defective)')
    except ProcessingError:raise
    except Exception as error:raise ProcessingError('Malformed raw or calibration FITS') from error
    meta['encoding']=dict(bitpix=bits,physical_sensor_bits=meta['SENSORBT'],unit='ADU' if role!='bad_pixel_map' else 'defect flag',
                          black_level=meta['BLACKLEV'] if meta['BLACKLEV'] is not None else meta['BLKLEVEL'],linearity=meta['LINEAR'])
    return Sensor(pixels,valid,meta,cfa_layout(meta,shape),hashlib.sha256(data).hexdigest(),pixel_hash)


def transformed(sensor,*,crop=None,flip_x=False,flip_y=False,transpose=False):
    """Explicit raw-array geometry utility; CFA parity follows every operation."""
    np,_=libraries();pixels=sensor.pixels;valid=sensor.valid
    tile=np.array(list(sensor.cfa['pattern'])).reshape(2,2) if sensor.cfa['state']=='verified' else None
    if crop is not None:
        if type(crop) is not tuple or len(crop)!=4 or any(type(v) is not int for v in crop):raise ProcessingError('Integer XYWH crop required')
        x,y,w,h=crop
        if min(x,y)<0 or min(w,h)<16 or x+w>pixels.shape[1] or y+h>pixels.shape[0]:raise ProcessingError('Crop outside sensor plane')
        pixels=pixels[y:y+h,x:x+w];valid=valid[y:y+h,x:x+w]
        if tile is not None:tile=np.array([[tile[(j+y)%2,(i+x)%2] for i in range(2)] for j in range(2)])
    if flip_x:
        if tile is not None:tile=tile[:,[(pixels.shape[1]-1)%2,pixels.shape[1]%2]]
        pixels=pixels[:,::-1];valid=valid[:,::-1]
    if flip_y:
        if tile is not None:tile=tile[[(pixels.shape[0]-1)%2,pixels.shape[0]%2],:]
        pixels=pixels[::-1];valid=valid[::-1]
    if transpose:
        pixels=pixels.T;valid=valid.T
        if tile is not None:tile=tile.T
    cfa=dict(sensor.cfa)
    if tile is not None:cfa['pattern']=''.join(tile.flat)
    meta=dict(sensor.metadata);meta['geometry_transform']=dict(crop=crop,flip_x=flip_x,flip_y=flip_y,transpose=transpose)
    if crop:
        yoffset=sensor.pixels.shape[0]-crop[1]-crop[3] if sensor.metadata.get('ROWORDER')=='BOTTOM-UP' else crop[1]
        for key,offset in (('XORGSUBF',crop[0]),('YORGSUBF',yoffset)):
            if meta.get(key) is not None:meta[key]+=offset
    if flip_y and meta.get('ROWORDER') in ('TOP-DOWN','BOTTOM-UP'):
        meta['ROWORDER']='BOTTOM-UP' if meta['ROWORDER']=='TOP-DOWN' else 'TOP-DOWN'
    if transpose:
        meta['XPIXSZ'],meta['YPIXSZ']=meta['YPIXSZ'],meta['XPIXSZ'];meta['ROWORDER']=None
    if tile is not None:meta.update(BAYERPAT=cfa['pattern'],CFAPAT=None,CFAORIG='STORED',XBAYROFF=0,YBAYROFF=0)
    return replace(sensor,pixels=pixels.copy(),valid=valid.copy(),cfa=cfa,metadata=meta)


def convolve3(values,kernel):
    np,_=libraries();out=np.zeros_like(values,dtype=np.float64);h,w=values.shape
    for j in range(3):
        for i in range(3):
            dy,dx=j-1,i-1;weight=kernel[j][i]
            if not weight:continue
            ya,yb=max(0,dy),min(h,h+dy);xa,xb=max(0,dx),min(w,w+dx)
            out[ya:yb,xa:xb]+=weight*values[ya-dy:yb-dy,xa-dx:xb-dx]
    return out


def reconstruct(pixels,valid,cfa,mode='auto'):
    np,_=libraries()
    if mode=='scalar' or cfa['state']!='verified':
        if mode in ('rgb','superpixel'):raise ProcessingError('Colour reconstruction unsupported: '+cfa['reason'])
        return pixels.copy(),valid.copy(),'raw scalar intensity',dict(colour_state=cfa['state'],reason=cfa['reason'])
    if mode=='superpixel':
        h,w=pixels.shape
        if h%2 or w%2:raise ProcessingError('Superpixel mode requires even dimensions')
        return pixels.reshape(h//2,2,w//2,2).mean(axis=(1,3)),valid.reshape(h//2,2,w//2,2).all(axis=(1,3)),'2x2 CFA scalar mean',dict(colour_state='verified',method='scalar superpixel')
    tile=np.array(list(cfa['pattern'])).reshape(2,2);yy,xx=np.indices(pixels.shape)
    layout=tile[yy%2,xx%2];channels=[];masks=[]
    kernel=((1,2,1),(2,4,2),(1,2,1))
    for colour in 'RGB':
        known=(layout==colour)&valid
        weights=convolve3(known.astype(float),kernel)
        total=convolve3(np.where(known,pixels,0),kernel)
        channel=np.divide(total,weights,out=np.zeros_like(total),where=weights>0)
        channel[known]=pixels[known]  # Measured channel sites remain exact.
        channels.append(channel);masks.append(weights>0)
    return np.stack(channels),valid&np.logical_and.reduce(masks),'linear Bayer RGB',dict(colour_state='verified',method='bilinear',pattern=cfa['pattern'],
            sensor_site_values=int(valid.sum()),interpolated_channel_samples=int(sum(int(m.sum()) for m in masks)-valid.sum()))


def compatible(light,master,role,*,exposure=False):
    if light.pixels.shape!=master.pixels.shape:raise ProcessingError(role+': sensor dimensions differ')
    if light.metadata['LINEAR'] is not True or master.metadata['LINEAR'] is not True:raise ProcessingError(role+': verified LINEAR=true sensor response required')
    required=('INSTRUME','SENSORID','CAMNUM','GAIN','OFFSET','XBINNING','YBINNING','READMODE','XORGSUBF','YORGSUBF')
    for key in required:
        if light.metadata[key] is None or master.metadata[key] is None:raise ProcessingError(role+': verified '+key+' required')
    for key in required+('SENSORID','XPIXSZ','YPIXSZ','ROWORDER'):
        if light.metadata[key]!=master.metadata[key]:raise ProcessingError(role+': sensor setting differs: '+key)
    if light.metadata.get('geometry_transform')!=master.metadata.get('geometry_transform'):raise ProcessingError(role+': raw geometry transforms differ')
    if light.cfa['state']=='unknown' or master.cfa['state']=='unknown':raise ProcessingError(role+': verified CFA or explicit monochrome declaration required')
    if (light.cfa['state'],light.cfa['pattern'])!=(master.cfa['state'],master.cfa['pattern']):raise ProcessingError(role+': stored CFA phase differs')
    if ('SYNTHETIC' in (light.metadata['ORIGSRC'],master.metadata['ORIGSRC']) and light.metadata['ORIGSRC']!=master.metadata['ORIGSRC']):raise ProcessingError(role+': synthetic and recorded sources cannot mix')
    if exposure:
        a,b=light.metadata['EXPTIME'],master.metadata['EXPTIME']
        if a is None or b is None or a!=b:raise ProcessingError(role+': measured EXPTIME must match exactly; no dark scaling')
    if exposure or role in ('bias','bad_pixel_map'):
        a,b=light.metadata['CCD-TEMP'],master.metadata['CCD-TEMP']
        if a is None or b is None or abs(a-b)>.5:raise ProcessingError(role+': sensor temperatures must be known and within 0.5 C')


def calibrate(light,masters,settings):
    np,_=libraries();pixels=light.pixels.copy();valid=light.valid.copy();provenance=[];corrected=0
    if (masters or settings['black_level']=='metadata') and light.metadata['LINEAR'] is not True:raise ProcessingError('Calibration requires verified LINEAR=true sensor samples')
    def use(role,against=light,exposure=False):
        master=masters[role];compatible(against,master,role,exposure=exposure)
        provenance.append(dict(role=role,sha256=master.sha256,pixel_sha256=master.pixel_sha256))
        return master
    dark=masters.get('dark');bias=masters.get('bias')
    if dark is not None and bias is not None and (masters.get('flat') is None or masters.get('dark_flat') is not None):raise ProcessingError('Raw dark includes bias: double subtraction refused')
    if dark is not None:
        dark=use('dark',exposure=True);pixels-=dark.pixels;valid&=dark.valid
    elif bias is not None:
        bias=use('bias');pixels-=bias.pixels;valid&=bias.valid
    elif settings['black_level']=='metadata':
        levels=[light.metadata[k] for k in ('BLACKLEV','BLKLEVEL') if light.metadata[k] is not None]
        if not levels or any(v!=levels[0] for v in levels) or light.metadata['BLACKSUB'] is True:raise ProcessingError('Unambiguous unapplied black-level metadata required')
        pixels-=levels[0];provenance.append(dict(role='black_level',value=levels[0]))
    flat=masters.get('flat')
    if flat is not None:
        flat=use('flat');response=flat.pixels.copy();flat_valid=flat.valid.copy()
        for key in ('FILTER','OPTICID'):
            if light.metadata[key] is None or light.metadata[key]!=flat.metadata[key]:raise ProcessingError('flat: matching verified '+key+' required')
        if masters.get('dark_flat') is not None:
            offset=use('dark_flat',against=flat,exposure=True);response-=offset.pixels;flat_valid&=offset.valid
        elif masters.get('bias') is not None:
            if flat.metadata['DARKNEGL'] is not True:raise ProcessingError('Bias-only flat correction requires verified DARKNEGL=true; otherwise use a dark-flat')
            offset=use('bias',against=flat);response-=offset.pixels;flat_valid&=offset.valid
        else:raise ProcessingError('Flat requires matching bias or dark-flat removal; raw flat pedestal cannot be guessed')
        if light.cfa['state']=='verified':
            # Normalize by colour, pooling the two green parities. This corrects
            # relative G1/G2 response while preserving the mean RGB throughput.
            normalization=[]
            for colour in 'RGB':
                positions=[(y,x) for y in range(2) for x in range(2) if light.cfa['pattern'][2*y+x]==colour]
                total=0.;count=0
                for y,x in positions:
                    values=response[y::2,x::2];good=flat_valid[y::2,x::2]&(values>0)
                    total+=float(values[good].sum());count+=int(good.sum())
                if not count:raise ProcessingError('Flat has no positive valid samples in a CFA colour')
                scale=total/count;normalization.append(scale)
                for y,x in positions:response[y::2,x::2]/=scale
        else:
            good=flat_valid&(response>0)
            if not good.any():raise ProcessingError('Flat has no positive valid samples')
            scale=float(np.mean(response[good]));response/=scale;normalization=[scale]
        # Very low response amplifies noise; mask, never clamp/replace with a plausible value.
        flat_valid&=np.isfinite(response)&(response>=.1)&(response<=10)
        valid&=flat_valid;pixels=np.divide(pixels,response,out=np.zeros_like(pixels),where=flat_valid)
        provenance.append(dict(role='flat_normalization',method='mean per CFA colour; green parities pooled' if light.cfa['state']=='verified' else 'mean',values=normalization,valid_response_range=[.1,10]))
    if masters.get('bad_pixel_map') is not None:
        defect=use('bad_pixel_map');bad=defect.pixels.astype(bool);step=2 if light.cfa['state']=='verified' else 1
        if int(bad.sum())>pixels.size*.01:raise ProcessingError('Defect map exceeds conservative one-percent correction limit')
        original=pixels.copy();source_valid=valid&~bad;h,w=pixels.shape
        for y,x in zip(*np.nonzero(bad)):
            neighbours=[original[y+dy,x+dx] for dy in (-step,0,step) for dx in (-step,0,step)
                        if (dy or dx) and 0<=y+dy<h and 0<=x+dx<w and source_valid[y+dy,x+dx]]
            if len(neighbours)>=3:pixels[y,x]=np.median(neighbours);valid[y,x]=True;corrected+=1
            else:valid[y,x]=False
        provenance.append(dict(role='defect_correction',method='same-CFA-parity neighbour median',corrected_samples=corrected))
    valid&=np.isfinite(pixels)
    if valid.mean()<.9:raise ProcessingError('Calibration leaves fewer than 90 percent valid sensor samples')
    return pixels,valid,dict(inputs=provenance,invalid_samples=int((~valid).sum()),corrected_samples=corrected,
                             arithmetic='float64; negative values retained; no clipping or dark scaling',
                             black_level='removed by dark/bias' if dark is not None or bias is not None else settings['black_level'])

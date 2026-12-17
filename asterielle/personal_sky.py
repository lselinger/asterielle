# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private original FITS and bounded, non-scientific TAN display previews."""
from collections import OrderedDict
from contextlib import closing, contextmanager
from hashlib import sha256
from io import BytesIO
import json
import math
import os
import re
import sqlite3
import struct
from threading import Lock
import zlib

from .https_certificates import private_directory
from .recorded_sky import open_registered, original_name

MAX_BYTES = 128 * 1024 ** 2
MAX_STORAGE = 2 * 1024 ** 3
MAX_IMAGES = 64
KEY = re.compile(r'[0-9a-f]{64}')
STRETCH = {'balanced': 4., 'faint': 15., 'linear': 0.}


def image_hdu(hdus):
    from astropy.io import fits
    candidates = [hdu for hdu in hdus if isinstance(hdu,(fits.PrimaryHDU,fits.ImageHDU))
                  and not isinstance(hdu,fits.CompImageHDU)
                  and hdu.header.get('NAXIS') in (2,3)
                  and hdu.name.upper() not in ('COVERAGE','WEIGHTS')]
    if not candidates:
        raise ValueError('Choose an uncompressed FITS with a two-dimensional image or a declared RGB raster.')
    if candidates[0] is hdus[0] and (len(candidates)==1 or 'CTYPE1' in hdus[0].header):
        return hdus[0]
    if len(candidates)!=1:
        raise ValueError('This FITS has several image planes. Export the desired image with its WCS.')
    return candidates[0]


def is_s30_pro(header):
    return str(header.get('TELESCOP','')).lower().startswith(('s30 pro','seestar s30 pro'))


def conflicting_cards(header,keys):
    seen={}
    for card in getattr(header,'cards',()):
        if card.keyword in keys:
            if card.keyword in seen and seen[card.keyword]!=card.value:
                return True
            seen[card.keyword]=card.value
    return False


def colour_order(header):
    """Read explicit RGB or Siril's native planar order without guessing a cube."""
    if conflicting_cards(header,{'CTYPE3','CORDER','PROGRAM'}):
        return None
    axis=str(header.get('CTYPE3','')).strip().upper()
    siril=bool(re.fullmatch(r'Siril [0-9][0-9A-Za-z.+ -]{0,40}',str(header.get('PROGRAM','')).strip()))
    if axis!='RGB' and not (siril and not axis):
        return None
    order=str(header.get('CORDER','RGB')).strip().upper()
    if len(order)==3 and set(order)==set('RGB'):
        return order
    return None


def image_shape(hdu, size):
    header=hdu.header
    width,height=header.get('NAXIS1'),header.get('NAXIS2')
    channels=3 if header.get('NAXIS')==3 else 1
    bits=header.get('BITPIX')
    order=colour_order(header)
    axis=str(header.get('CTYPE3','')).strip().upper()
    combine=header.get('NCOMBINE')
    stack=(not axis and is_s30_pro(header) and (width,height)==(2160,3840) and
           header.get('ROWORDER')=='TOP-DOWN' and bits==-32 and type(combine) is int and combine>1)
    if (any(type(n) is not int or not 16<=n<=8192 for n in (width,height))
            or width*height>16_777_216 or width*height*channels>26_214_400
            or bits not in (8,16,32,64,-32,-64)
            or channels==3 and (header.get('NAXIS3')!=3 or not (order or stack or axis=='RGB'))):
        raise ValueError('The FITS dimensions or encoding are unsupported. Use a scalar plane, a declared RGB image or a supported stack.')
    if hdu.fileinfo()['datLoc']+width*height*channels*abs(bits)//8>size:
        raise ValueError('The FITS image plane is incomplete.')
    if any(key in header and (type(header[key]) not in (int,float) or not math.isfinite(header[key]))
           for key in ('BSCALE','BZERO')):
        raise ValueError('The FITS pixel scaling is invalid.')
    return width,height,'scalar' if channels==1 else order or 'intensity'


def coverage_mask(hdus, width, height, size):
    """Open and verify the optional positive-support plane in raw FITS units."""
    from astropy.io import fits

    # Match FITS extension names the same way as Astropy's named HDU lookup.
    matches = [hdu for hdu in hdus if hdu.name.upper() == 'COVERAGE']
    if not matches:
        return None
    if len(matches) > 1:
        raise ValueError('The FITS has multiple coverage mask extensions.')
    hdu, = matches
    header = hdu.header
    bits = header.get('BITPIX')
    if (not isinstance(hdu, fits.ImageHDU) or isinstance(hdu, fits.CompImageHDU)
            or hdu.shape != (height, width) or bits not in (8, 16, 32, -32)
            or hdu.fileinfo()['datLoc'] + width * height * abs(bits) // 8 > size
            or conflicting_cards(header, {'BLANK', 'BSCALE', 'BZERO'})):
        raise ValueError('The FITS coverage mask is unsupported or truncated.')
    scale, zero = header.get('BSCALE', 1), header.get('BZERO', 0)
    blank = header.get('BLANK') if bits > 0 else None
    if (any(type(value) not in (int, float) or not math.isfinite(value) for value in (scale, zero))
            or not scale or blank is not None and type(blank) is not int):
        raise ValueError('The FITS coverage mask scaling or BLANK value is invalid.')
    for key, check in (('CHECKSUM', hdu.verify_checksum), ('DATASUM', hdu.verify_datasum)):
        if key in header and check() != 1:
            raise ValueError('The FITS coverage mask checksum did not verify.')
    return hdu.data, scale, zero, blank


def coverage_valid_rows(mask, start, stop):
    import numpy as np

    raw, scale, zero, blank = mask
    part = raw[start:stop]
    with np.errstate(over='ignore', invalid='ignore'):
        physical = part.astype(np.float64) * scale + zero
    valid = np.isfinite(physical) & (physical > 0)
    if blank is not None:
        valid &= part != blank
    return valid


def celestial_wcs(header):
    import numpy as np
    from astropy.wcs import WCS
    for axis in (1,2):
        if not all(f'{key}{axis}' in header for key in ('CTYPE','CRPIX','CRVAL')):
            raise ValueError('The FITS celestial WCS is incomplete.')
        if not (f'CDELT{axis}' in header or any(f'CD{axis}_{j}' in header for j in (1,2))):
            raise ValueError('The FITS WCS does not declare its pixel scale.')
    for key in header:
        if re.match(r'^(CPDIS|DP[12]|D2IM|DET2IM|WCSDVARR)',key):
            raise ValueError('FITS lookup-table distortions are unsupported for Sky Canvas.')
        if key in ('A_ORDER','B_ORDER','AP_ORDER','BP_ORDER') and (
                type(header[key]) is not int or not 0<=header[key]<=9):
            raise ValueError('This SIP distortion order is unsupported.')
    # WCSLIB may silently use one of several conflicting cards.
    cards={}
    for card in header.cards:
        key=card.keyword
        if re.match(r'^(NAXIS|CTYPE|CUNIT|RADESYS|EQUINOX|CRPIX|CRVAL|CD|PC|PV|A_|B_|AP_|BP_)',key):
            if key in cards and cards[key]!=card.value:
                raise ValueError('The FITS contains conflicting WCS or geometry cards.')
            cards[key]=card.value
    if any('-TAB' in str(header[f'CTYPE{i}']) for i in (1,2)):
        raise ValueError('Tabular celestial WCS is unsupported.')
    wcs=WCS(header,naxis=[1,2])
    if not wcs.is_celestial:
        raise ValueError('The FITS needs a two-axis celestial WCS.')
    singular=np.linalg.svd(wcs.pixel_scale_matrix,compute_uv=False)
    if not np.isfinite(singular).all() or singular[-1]<=1e-8 or singular[0]/singular[-1]>100:
        raise ValueError('The FITS celestial WCS has a degenerate pixel transform.')
    return wcs


def solve_wcs(hdu, stack_plane=None):
    """Reuse the qualified S30 Pro centroid fit. Persist only its WCS sidecar."""
    import numpy as np
    from . import field_astrometry as solver
    header=hdu.header
    if hdu.shape[-2:]!=(3840,2160) or not is_s30_pro(header) or (len(hdu.shape)!=2 and stack_plane is None):
        raise ValueError('Local solving supports full S30 Pro telephoto exposures and supported stacks with approximate pointing.')
    ra,dec=header.get('RA'),header.get('DEC')
    if not all(type(v) in (float,int) and math.isfinite(v) for v in (ra,dec)) or not (0<=ra<360 and -90<=dec<=90):
        raise ValueError('The original needs approximate J2000 pointing for the local solve.')
    if stack_plane is None:
        centres=solver.image_points(solver._unsigned_image(hdu),solver.bayer_pattern(header))
    else:
        # Photometry and the FITS remain untouched. Quantise a temporary
        # intensity plane for the same centroid detector used on raw lights.
        sampled=stack_plane.ravel()[::8]
        sampled=sampled[np.isfinite(sampled)]
        if not sampled.size:
            raise ValueError('The stack has no finite stellar samples.')
        low,high=np.percentile(sampled,[5,99.9])
        if not high>low:
            raise ValueError('The stack has insufficient stellar contrast for local solving.')
        normalized=np.clip((stack_plane-low)/(high-low),0,1)
        centres=solver.centroid_points(np.rint(np.nan_to_num(normalized)*65535).astype(np.uint16))
    wcs,catalogue=solver.catalogue_plane((ra,dec),hdu.shape[-2:])
    count,rms,affine,held=solver.measured_fit(centres,catalogue,hdu.shape[-2:])
    if not math.isfinite(held) or held>2:
        raise ValueError('Held-out catalogue star positions did not verify the local solve.')
    middle=np.array([2159,3839])/2
    wcs.wcs.crpix=middle+1-np.linalg.solve(affine[:2].T,affine[2])
    wcs.wcs.pc=affine[:2].T
    wcs.wcs.radesys='FK5'
    wcs.wcs.equinox=2000.
    wcs.wcs.set()
    return wcs,dict(stars=count,rms_px=float(rms),held_px=float(held),catalogue='HYG v4.1 J2000')


def view_geometry(source, width, height):
    import numpy as np
    from astropy.coordinates import FK5,FK4,ICRS,Galactic
    from astropy.wcs import WCS
    frame=FK5(equinox='J2000')
    x,y=np.meshgrid(np.linspace(0,width-1,17),np.linspace(0,height-1,17))
    directions=source.pixel_to_world(x,y)
    if not isinstance(directions.frame,(FK5,FK4,ICRS,Galactic)):
        raise ValueError('Use a fixed equatorial or Galactic image system.')
    from astropy.wcs import NoConvergence
    try:
        rx,ry=source.world_to_pixel(directions)
    except NoConvergence as error:
        raise ValueError('The FITS WCS could not be inverted across the image.') from error
    if not np.isfinite(rx).all() or not np.isfinite(ry).all() or np.max(np.hypot(rx-x,ry-y))>.05:
        raise ValueError('The FITS WCS does not round-trip over the image.')
    fixed=directions.transform_to(frame)
    middle_x,middle_y=(width-1)/2,(height-1)/2
    centre=source.pixel_to_world(middle_x,middle_y).transform_to(frame)
    if not np.all(fixed.separation(centre).deg<30):
        raise ValueError('This image exceeds the 30° Sky Canvas radius.')
    target=WCS(naxis=2)
    target.wcs.ctype=['RA---TAN','DEC--TAN']
    target.wcs.crpix=[1,1]
    target.wcs.crval=[centre.ra.deg,centre.dec.deg]
    target.wcs.cdelt=[-1,1]
    target.wcs.radesys='FK5'
    target.wcs.equinox=2000.
    u,v=target.world_to_pixel(fixed)
    # A folded or near-degenerate WCS cannot identify a unique footprint.
    dux,duy=np.diff(u,axis=1)[:-1],np.diff(u,axis=0)[:,:-1]
    dvx,dvy=np.diff(v,axis=1)[:-1],np.diff(v,axis=0)[:,:-1]
    area=dux*dvy-duy*dvx
    if not np.isfinite(area).all() or np.min(abs(area))<1e-16 or np.any(np.sign(area)!=np.sign(area[0,0])):
        raise ValueError('The FITS WCS folds or is singular inside the image.')
    # Measure the source raster axes at its geometric midpoint, before
    # resampling it into the north-up preview. Array rows increase down.
    alignment=None
    if abs(centre.dec.deg)<90-1e-9:
        neighbours=source.pixel_to_world(
            [middle_x-.5,middle_x+.5,middle_x,middle_x],
            [middle_y,middle_y,middle_y-.5,middle_y+.5]).transform_to(frame)
        tx,ty=target.world_to_pixel(neighbours)
        column=np.array([tx[1]-tx[0],ty[1]-ty[0]])
        row=np.array([tx[3]-tx[2],ty[3]-ty[2]])
        determinant=column[0]*row[1]-column[1]*row[0]
        if (np.isfinite([column,row]).all() and abs(determinant)>=1e-16
                and np.sign(determinant)==np.sign(area[0,0])):
            scales=np.degrees(2*np.arctan(np.radians([np.linalg.norm(column),np.linalg.norm(row)])/2))*3600
            mid=len(fixed)//2
            alignment=dict(
                pa_deg=math.degrees(math.atan2(row[0],-row[1]))%360%360,
                column_pa_deg=math.degrees(math.atan2(-column[0],column[1]))%360%360,
                parity=-1 if determinant>0 else 1,
                column_arcsec=float(scales[0]),row_arcsec=float(scales[1]),
                column_span_deg=float(fixed[mid,0].separation(fixed[mid,-1]).deg),
                row_span_deg=float(fixed[0,mid].separation(fixed[-1,mid]).deg),
            )
    dx=np.linspace(0,width-1,257)
    dy=np.linspace(0,height-1,257)
    edge=source.pixel_to_world(np.r_[dx,dx,np.zeros(257),np.full(257,width-1)],
                               np.r_[np.zeros(257),np.full(257,height-1),dy,dy]).transform_to(frame)
    ex,ey=target.world_to_pixel(edge)
    if not np.isfinite(ex).all() or not np.isfinite(ey).all() or not np.all(edge.separation(centre).deg<30):
        raise ValueError('The FITS WCS edge is outside the supported display field.')
    u,v=np.r_[u.ravel(),ex],np.r_[v.ravel(),ey]
    span=max(np.ptp(u),np.ptp(v))
    step=float(span/max(1,min(1022,max(width,height)-2)))
    left,top=float(u.min()-step),float(v.max()+step)
    w,h=int(math.ceil(np.ptp(u)/step))+2,int(math.ceil(np.ptp(v)/step))+2
    return target,dict(ra_hours=float(centre.ra.hour)%24,dec_degrees=float(centre.dec.deg),
                       left=math.radians(left),top=math.radians(top),step=math.radians(step),
                       width=w,height=h,source_width=width,source_height=height,alignment=alignment)


def display_pixels(hdu,layout):
    import numpy as np

    raw=hdu.data
    if layout=='intensity':
        pixels=np.mean(raw,axis=0,dtype=np.float32)
    elif layout=='scalar':
        pixels=np.array(raw,dtype=np.float32)
    else:
        pixels=np.empty(raw.shape,dtype=np.float32)
        for channel,index in zip(pixels,map(layout.index,'RGB')):
            channel[:]=raw[index]
            if 'BLANK' in hdu.header:
                channel[raw[index]==hdu.header['BLANK']]=np.nan
    if 'BLANK' in hdu.header and layout in ('scalar','intensity'):
        mask=raw==hdu.header['BLANK']
        pixels[mask.any(axis=0) if layout=='intensity' else mask]=np.nan
    pixels*=hdu.header.get('BSCALE',1)
    pixels+=hdu.header.get('BZERO',0)
    return pixels


def bayer_display(hdu):
    """Display-only interpolation using the declared stored-array CFA phase."""
    from .scientific import cfa_layout
    import cv2
    import numpy as np

    header=hdu.header
    if (header.get('NAXIS')!=2 or header.get('BITPIX') not in (8,16) or
            not (header.get('BAYERPAT') or header.get('CFAPAT')) or header.get('BSCALE',1)<=0):
        return None
    cards={'BAYERPAT','CFAPAT','CFAORIG','COLORTYP','XBAYROFF','YBAYROFF','ROWORDER','ORIGIN','XBINNING','YBINNING'}
    if conflicting_cards(header,cards):
        return None
    layout=cfa_layout(header,hdu.shape)
    if layout['state']!='verified':
        return None
    raw=hdu.data
    bias=32768 if header['BITPIX']==16 else 0
    stored=(raw.astype(np.uint16)^bias) if bias else raw
    code=getattr(cv2,f"COLOR_Bayer{layout['pattern']}2RGB")
    pixels=cv2.demosaicing(stored,code).transpose(2,0,1).astype(np.float32)
    pixels-=bias
    pixels*=header.get('BSCALE',1)
    pixels+=header.get('BZERO',0)
    if 'BLANK' in header:
        pixels[:,raw==header['BLANK']]=np.nan
    return pixels


def rgb_profile(hdus, size):
    """Accept a bounded Siril ICC byte extension for browser colour management."""
    if 'ICCPROFILE' not in hdus:
        return None
    hdu=hdus['ICCPROFILE']
    if (hdu.header.get('BITPIX')!=8 or hdu.header.get('NAXIS')!=1 or
            not 132<=hdu.header['NAXIS1']<=262144 or hdu.header.get('BSCALE',1)!=1 or
            hdu.header.get('BZERO',0)!=0 or hdu.fileinfo()['datLoc']+hdu.header['NAXIS1']>size):
        return None
    profile=hdu.data.tobytes()
    if (struct.unpack_from('>I',profile)[0]!=len(profile) or profile[16:20]!=b'RGB ' or
            profile[36:40]!=b'acsp' or profile[20:24] not in (b'XYZ ',b'Lab ')):
        return None
    tags=struct.unpack_from('>I',profile,128)[0]
    if not 0<tags<=128 or 132+12*tags>len(profile):
        return None
    for _,offset,length in struct.iter_unpack('>4sII',profile[132:132+12*tags]):
        if offset<132+12*tags or length<8 or offset+length>len(profile):
            return None
    return profile


def embed_profile(png,profile):
    # PNG starts with its signature and one fixed-size IHDR chunk.
    chunk=b'iCCP'+b'FITS RGB profile\0\0'+zlib.compress(profile)
    return png[:33]+struct.pack('>I',len(chunk)-4)+chunk+struct.pack('>I',zlib.crc32(chunk))+png[33:]


def stretch_display(samples, low, high, strength):
    import numpy as np

    # A common black point and gain leave channel ratios relative to black
    # intact, even when a highlight exceeds the shared white point.
    normal=np.maximum((samples-low)/(high-low),0)
    driver=normal.max(axis=0)
    tone=np.minimum(driver,1)
    if strength:
        tone=np.arcsinh(strength*tone)/np.arcsinh(strength)
    gain=np.divide(tone,driver,out=np.ones_like(driver),where=driver>0)
    return normal*gain


def preview(data, stretch, *, solve=False, registration=None):
    import cv2
    import numpy as np
    from astropy.io import fits
    from astropy.wcs import NoConvergence

    if not 2880<=len(data)<=MAX_BYTES or len(data)%2880 or not data.startswith(b'SIMPLE  '):
        raise ValueError('Choose an uncompressed FITS of at most 128 MiB.')
    with fits.open(BytesIO(data),memmap=False,do_not_scale_image_data=True) as hdus:
        try:
            hdus[32]
        except IndexError:
            pass
        else:
            raise ValueError('Choose a FITS with at most 32 HDUs.')
        hdus.verify('exception')
        hdu=hdus[registration['hdu']] if registration else image_hdu(hdus)
        width,height,layout=image_shape(hdu,len(data))
        if not all(hdu.header.get(key) is None or method()==1 for key,method in (
                ('CHECKSUM',hdu.verify_checksum),('DATASUM',hdu.verify_datasum))):
            raise ValueError('The FITS image checksum did not verify.')
        stack_plane=None
        if registration:
            source=celestial_wcs(fits.Header.fromstring(registration['header'],sep='\n'))
        else:
            has_wcs=any(key in hdu.header for key in ('CTYPE1','CTYPE2','CRVAL1','CRVAL2','CRPIX1','CRPIX2'))
            if has_wcs:
                source=celestial_wcs(hdu.header)
                proof={'kind':'FITS WCS'}
            elif solve:
                if hdu.header.get('NAXIS')==3:
                    # Keep the already-qualified intensity solve independent of colour display.
                    stack_plane=display_pixels(hdu,'intensity')
                source,details=solve_wcs(hdu,stack_plane)
                proof=dict(kind='Local catalogue solve',**details)
            else:
                raise ValueError('This image lacks a celestial WCS. Use a plate-solved FITS or try the local S30 Pro solver.')
            registration=dict(hdu=hdus.index_of(hdu),header=source.to_header(relax=True).tostring(sep='\n'),proof=proof)
            source=celestial_wcs(fits.Header.fromstring(registration['header'],sep='\n'))
        target,geometry=view_geometry(source,width,height)
        pixels=bayer_display(hdu) if layout=='scalar' else None
        bayer=pixels is not None
        if pixels is None:
            pixels=stack_plane if layout=='intensity' and stack_plane is not None else display_pixels(hdu,layout)
        if pixels.ndim==2:pixels=pixels[None,:,:]
        colour=len(pixels)==3
        profile=rgb_profile(hdus,len(data)) if colour and not bayer else None
        if bayer:geometry['display']='FITS Bayer RGB · display interpolation'
        elif colour:geometry['display']='FITS RGB · embedded colour profile' if profile else 'FITS RGB'
        elif layout=='intensity':geometry['display']='FITS intensity · colour plane order unavailable'
        else:geometry['display']='Monochrome FITS'
        valid=np.isfinite(pixels).all(axis=0)
        mask=coverage_mask(hdus,width,height,len(data))
        if mask is not None:
            for start in range(0,height,256):
                stop=min(height,start+256)
                valid[start:stop] &= coverage_valid_rows(mask,start,stop)
        if bayer and not valid.all():
            # An invalid neighbour may have contributed to the local demosaic.
            valid=cv2.erode(valid.astype(np.uint8),np.ones((3,3),np.uint8)).astype(bool)
        count=int(valid.sum())
        if count<16:
            raise ValueError('The FITS has too few valid image samples.')
        stride=max(1,int(math.sqrt(width*height/300000)))
        samples=pixels[:,::stride,::stride][:,valid[::stride,::stride]]
        if not samples.size:samples=pixels[:,valid]
        low,high=np.percentile(samples,[.5,99.8])
        if not np.isfinite([low,high]).all() or low==high:
            raise ValueError('The FITS has insufficient contrast for a photographic preview.')
        out=np.zeros((geometry['height'],geometry['width'],4),np.uint8)
        step,left,top=map(math.degrees,(geometry['step'],geometry['left'],geometry['top']))
        weight=valid.astype(np.float32)
        pixels[:,~valid]=0
        strength=STRETCH[stretch]
        for first in range(0,len(out),64):
            rows=np.arange(first,min(len(out),first+64))
            xx,yy=np.meshgrid(left+(np.arange(out.shape[1])+.5)*step,top-(rows+.5)*step)
            try:
                px,py=source.world_to_pixel(target.pixel_to_world(xx,yy))
            except NoConvergence as error:
                raise ValueError('The celestial WCS could not be inverted for this preview.') from error
            mx=np.where(np.isfinite(px),px,-100).astype(np.float32)
            my=np.where(np.isfinite(py),py,-100).astype(np.float32)
            measured=(mx>=0)&(mx<=width-1)&(my>=0)&(my<=height-1)
            measured &= cv2.remap(weight,mx,my,cv2.INTER_LINEAR)>=1
            dest=out[rows[0]:rows[-1]+1]
            samples=np.stack([cv2.remap(plane,mx,my,cv2.INTER_LINEAR) for plane in pixels[::-1]])
            normal=stretch_display(samples,low,high,strength)
            dest[:,:,:3]=np.where(measured[:,:,None],np.rint(255*normal.transpose(1,2,0)),0).astype(np.uint8)
            dest[:,:,3]=measured.astype(np.uint8)*255
        if not out[:,:,3].any():
            raise ValueError('The WCS preview has no verified image coverage.')
        encoded,buffer=cv2.imencode('.png',out,[cv2.IMWRITE_PNG_COMPRESSION,2])
        if not encoded:raise ValueError('The display preview could not be encoded.')
        png=buffer.tobytes()
        return registration,geometry,embed_profile(png,profile) if profile else png


def astrometry_proof(registration):
    return {key:value for key,value in registration['proof'].items() if key!='display'}


class PersonalSky:
    def __init__(self, directory, archives, native_products):
        self.directory=directory/'personal-sky'
        self.archives=archives
        self.native_products=native_products
        self.lock=Lock()
        self.cache=OrderedDict()

    @contextmanager
    def db(self):
        import stat
        fd=private_directory(self.directory)
        try:
            db_fd=os.open('images.sqlite',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=fd)
            try:
                info=os.fstat(db_fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_nlink!=1:
                    raise OSError('Unsafe personal sky storage.')
                with closing(sqlite3.connect(f'/proc/self/fd/{fd}/images.sqlite')) as db,db:
                    db.execute('''CREATE TABLE IF NOT EXISTS image (
                        digest TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT, bytes BLOB,
                        registration TEXT NOT NULL)''')
                    yield db
            finally:os.close(db_fd)
        finally:os.close(fd)

    @contextmanager
    def preparing(self):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError('A personal sky preview is already being prepared. Try again shortly.')
        try:yield
        finally:self.lock.release()

    def list(self):
        if not self.directory.exists():
            return []
        with self.db() as db:
            return [dict(id=key,name=name,linked=bool(link),**astrometry_proof(json.loads(solved)))
                    for key,name,link,solved in db.execute('SELECT digest,name,source,registration FROM image ORDER BY rowid DESC')]

    def archive_file(self, source):
        name=source['file']
        dataset=source['dataset']
        _,directory=self.archives[dataset]
        if name=='native-stack':
            return self.native_products[dataset]['fits']
        if not original_name(name):
            raise ValueError('Choose a FITS original from the registered archive.')
        return directory/name

    @staticmethod
    def file_identity(stream):
        stat=os.fstat(stream.fileno())
        if not 2880<=stat.st_size<=MAX_BYTES:
            raise ValueError('Choose a FITS of at most 128 MiB.')
        return (stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)

    def read_archive(self,source):
        with open_registered(self.archive_file(source)) as stream:
            first=self.file_identity(stream)
            content=stream.read(MAX_BYTES+1)
            if first!=self.file_identity(stream) or len(content)!=first[2]:
                raise ValueError('The archive file changed while reading. Review the original and link it again.')
        return content,first

    def add(self, *, content=None, name, source=None, solve=False):
        if not isinstance(name,str) or not 1<=len(name)<=255 or not name.isprintable():
            raise ValueError('Choose a FITS file with a valid name.')
        with self.preparing():
            if source is not None:
                content,identity=self.read_archive(source)
            else:identity=None
            digest=sha256(content).hexdigest()
            with self.db() as db:
                old=db.execute('SELECT name,source,registration FROM image WHERE digest=?',(digest,)).fetchone()
                if old:
                    old_name,link,registration=old
                    return dict(id=digest,name=old_name,linked=bool(link),**astrometry_proof(json.loads(registration)))
                count,total=db.execute('SELECT count(*),coalesce(sum(length(bytes)),0) FROM image').fetchone()
                if count>=MAX_IMAGES or source is None and total+len(content)>MAX_STORAGE:
                    raise ValueError('The personal sky library has reached its storage limit.')
            registration,geometry,png=preview(content,'balanced',solve=solve)
            with self.db() as db:
                db.execute('INSERT INTO image VALUES (?,?,?,?,?)',(digest,name,json.dumps(source) if source else None,
                           content if source is None else None,json.dumps(registration,allow_nan=False)))
            result=dict(id=digest,name=name,linked=bool(source),**registration['proof'])
            self.remember((digest,'balanced'),(dict(result,**geometry),png,identity,source))
            return result

    def remember(self,key,result):
        self.cache[key]=result
        self.cache.move_to_end(key)
        while len(self.cache)>3:self.cache.popitem(last=False)

    def get(self,digest,stretch):
        key=(digest,stretch)
        with self.preparing():
            prior=self.cache.get(key)
            if prior:
                metadata,png,cached_identity,link=prior
                identity=None
                if link:
                    with open_registered(self.archive_file(link)) as stream:
                        identity=self.file_identity(stream)
                if identity==cached_identity:
                    # Registration is immutable. SQLite may otherwise walk
                    # the FITS BLOB overflow pages even for a metadata read.
                    self.cache.move_to_end(key)
                    return metadata,png
                del self.cache[key]
            with self.db() as db:
                name,source,registration=db.execute(
                    'SELECT name,source,registration FROM image WHERE digest=?',(digest,)).fetchone() or (None,None,None)
                if name is None:raise FileNotFoundError()
                link=json.loads(source) if source else None
                if link:content,identity=self.read_archive(link)
                else:
                    content,=db.execute('SELECT bytes FROM image WHERE digest=?',(digest,)).fetchone()
                    identity=None
            if sha256(content).hexdigest()!=digest:
                raise ValueError('The FITS bytes no longer match this registration. Import the current file separately.')
            info=json.loads(registration)
            _,geometry,png=preview(content,stretch,registration=info)
            result=dict(id=digest,name=name,linked=bool(link),**astrometry_proof(info),**geometry)
            self.remember(key,(result,png,identity,link))
            return result,png

    def original(self,digest):
        with self.db() as db:
            row=db.execute('SELECT bytes FROM image WHERE digest=? AND source IS NULL',(digest,)).fetchone()
        if row is None:raise FileNotFoundError()
        data,=row
        if sha256(data).hexdigest()!=digest:raise ValueError('The stored original did not verify.')
        return data


ROUTE='/api/framing/v1/personal'
STORE_LOCK=Lock()


def store(handler):
    from .storage import Paths
    server=handler.server
    with STORE_LOCK:
        if not hasattr(server,'personal_sky'):
            server.personal_sky=PersonalSky(Paths.read(handler.settings().directory).data,
                getattr(server,'recorded_datasets',{}),getattr(server,'recorded_native_products',{}))
        return server.personal_sky


def get(handler,url):
    from urllib.parse import parse_qs
    from .recorded_sky import original_names
    from astropy.io.fits.verify import VerifyError
    try:
        library=store(handler)
        query=parse_qs(url.query,max_num_fields=2,strict_parsing=True)
        if url.path==ROUTE and not query:
            archives=[dict(id=key,name=value[0]) for key,value in library.archives.items()]
            handler.reply(200,dict(images=library.list(),archives=archives))
            return
        if url.path==ROUTE+'/archive' and set(query)=={'dataset'}:
            dataset,=query['dataset']
            files=original_names(library.archives[dataset][1])
            if 'fits' in library.native_products.get(dataset,{}):files.insert(0,'native-stack')
            handler.reply(200,dict(files=files[:200],limited=len(files)>200))
            return
        suffix=url.path.removeprefix(ROUTE+'/').split('/')
        digest=suffix[0]
        if not KEY.fullmatch(digest):
            raise FileNotFoundError()
        if suffix[1:]==['original'] and not query:
            data=library.original(digest)
            handler.response_headers={'Content-Disposition':f'attachment; filename="personal-sky-{digest[:12]}.fits"'}
            handler.reply(200,data,'application/fits')
            return
        stretch,=query.get('stretch',['balanced'])
        if set(query)-{'stretch'} or stretch not in STRETCH or suffix[1:] not in ([],['preview']):
            raise ValueError('Choose a supported display stretch.')
        metadata,png=library.get(digest,stretch)
        if suffix[1:]:handler.reply(200,png,'image/png')
        else:handler.reply(200,metadata)
    except (FileNotFoundError,KeyError):
        handler.reply(404,{'error':'This personal image or archive is unavailable.'})
    except RuntimeError as error:
        handler.reply(409,{'error':str(error)})
    except (ValueError,TypeError,VerifyError) as error:
        handler.reply(400,{'error':str(error)[:240]})
    except (OSError,sqlite3.Error):
        handler.reply(503,{'error':'Private image storage is unavailable.'})


UPLOAD=Lock()


def post(handler):
    from urllib.parse import unquote
    from astropy.io.fits.verify import VerifyError
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in to import a personal sky image.')
        return
    if not UPLOAD.acquire(blocking=False):
        handler.reply(409,{'error':'A FITS import is in progress.'})
        return
    try:
        kind=handler.headers.get('Content-Type')
        size=int(handler.headers.get('Content-Length','0'))
        library=store(handler)
        if kind=='application/fits' and 2880<=size<=MAX_BYTES:
            name=unquote(handler.headers.get('X-Sky-Filename',''),errors='strict')
            if not original_name(name):
                raise ValueError('Choose a FITS file with a valid name.')
            content=handler.rfile.read(size)
            if len(content)!=size:raise ValueError('The FITS upload ended early.')
            value=library.add(content=content,name=name,solve=handler.headers.get('X-Sky-Solve')=='1')
        elif kind=='application/json' and 0<size<=2048:
            from .device_registry import _unique
            args=json.loads(handler.rfile.read(size),object_pairs_hook=_unique)
            if (not isinstance(args,dict) or set(args)!={'dataset','file','solve'}
                    or not all(isinstance(args[k],str) for k in ('dataset','file')) or type(args['solve']) is not bool):
                raise ValueError('Choose a FITS file from the registered archive.')
            source=dict(dataset=args['dataset'],file=args['file'])
            file=library.archive_file(source)
            value=library.add(source=source,name=file.name,solve=args['solve'])
        else:
            raise ValueError('Choose a FITS up to 128 MiB or link a registered archive image.')
        handler.reply(200,value)
    except (ValueError,TypeError,UnicodeError,VerifyError,RecursionError) as error:
        handler.reply(400,{'error':str(error)[:240]})
    except KeyError:
        handler.reply(404,{'error':'The selected archive is unavailable.'})
    except RuntimeError as error:
        handler.reply(409,{'error':str(error)})
    except (OSError,sqlite3.Error):
        handler.reply(503,{'error':'This FITS could not be read or private storage is unavailable. Existing originals were kept.'})
    finally:UPLOAD.release()

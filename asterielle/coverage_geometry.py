# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative whole-cell support in a saved composition's FK5 TAN plane."""
import base64
from io import BytesIO
import math

import numpy as np

from .mosaic import basis
from .personal_sky import celestial_wcs, coverage_mask, coverage_valid_rows, image_hdu, image_shape

MODEL = 'tan-sip-whole-cell-v3'
GRID = 64
TILE = 16


def rays(coordinates):
    from astropy.coordinates import FK5
    return coordinates.transform_to(FK5(equinox='J2000')).cartesian.xyz.value.T


def coefficients(values):
    return [(i,j,value) for i,row in enumerate(values) for j,value in enumerate(row) if value]


def power(lo, hi, degree):
    left,right=lo**degree,hi**degree
    low=np.minimum(left,right)
    if degree and degree%2==0:
        low=np.where((lo<=0)&(hi>=0),0.,low)
    return low,np.maximum(left,right)


def polynomial(terms, lo, hi):
    lower=np.zeros_like(lo[0],dtype=float)
    upper=np.zeros_like(lower)
    budget=np.zeros_like(lower)
    for i,j,value in terms:
        a,b=power(lo[0],hi[0],i)
        c,d=power(lo[1],hi[1],j)
        products=np.array([a*c,a*d,b*c,b*d])*value
        lower+=products.min(axis=0)
        upper+=products.max(axis=0)
        budget+=np.abs(products).max(axis=0)
    # Inflate round-off outwards before using the interval as evidence.
    margin=(1+budget)*1e-12
    return lower-margin,upper+margin


def contraction(terms, low, high):
    bound=[]
    for poly in terms:
        derivatives=([(i-1,j,v*i) for i,j,v in poly if i],
                     [(i,j-1,v*j) for i,j,v in poly if j])
        bound.append(sum(max(abs(v) for v in polynomial(axis,low,high)) for axis in derivatives))
    if not max(bound)<.9:
        raise ValueError('The SIP distortion has no supported inverse bound across the raster.')
    return max(bound)


def wcs_model(wcs, width, height, proof):
    from copy import deepcopy
    from astropy.coordinates import FK5, ICRS
    from astropy.wcs.utils import wcs_to_celestial_frame
    frame=wcs_to_celestial_frame(wcs)
    if (not isinstance(frame,(FK5,ICRS)) or
        not all(str(v).endswith(('-TAN','-TAN-SIP')) for v in wcs.wcs.ctype) or wcs.wcs.get_pv()):
        raise ValueError('Coverage supports equatorial TAN and bounded TAN-SIP registration.')
    local=deepcopy(wcs)
    local.sip=None
    origin=wcs.wcs.crpix-1
    step=512
    points=origin+np.array([[0,0],[step,0],[0,step]])
    c,x,y=rays(local.pixel_to_world(*points.T))
    d=np.array([(x/(c@x)-c)/step,(y/(c@y)-c)/step])
    inverse=np.linalg.inv(np.column_stack([c,*d]))
    terms=[coefficients(wcs.sip.a),coefficients(wcs.sip.b)] if wcs.sip else [[],[]]
    domain=(np.array([-.5,-.5])-origin,np.array([width-.5,height-.5])-origin)
    if terms!=[[],[]]:
        contraction(terms,*domain)
    probes=np.array([[x,y] for x in (-.5,(width-1)/2,width-.5) for y in (-.5,(height-1)/2,height-.5)])
    offsets=probes-origin
    if wcs.sip:
        offsets=offsets+np.column_stack([np.polynomial.polynomial.polyval2d(*offsets.T,k)
                                       for k in (wcs.sip.a,wcs.sip.b)])
    measured=rays(wcs.pixel_to_world(*probes.T))
    model=c+offsets@d
    model/=np.linalg.norm(model,axis=1)[:,None]
    if not np.isfinite(measured).all() or np.max(np.linalg.norm(model-measured,axis=1))>1e-9:
        raise ValueError('The coverage model did not reproduce the registered WCS.')
    centre=measured[4]
    # Direction from the raster centre towards decreasing FITS array row,
    # consistent with Personal Sky Canvas. Parity is increasing column/row.
    mid=(width-1)/2,(height-1)/2
    face=rays(wcs.pixel_to_world([mid[0],mid[0]+1,mid[0]],[mid[1],mid[1],mid[1]-1]))
    ra=math.atan2(centre[1],centre[0])%(2*math.pi)
    dec=math.asin(float(centre[2]))
    _,west,north=map(np.array,basis(ra*12/math.pi,math.degrees(dec)))
    angle=math.degrees(math.atan2(-face[2]@west,face[2]@north))%360
    spans=[math.degrees(math.atan2(np.linalg.norm(np.cross(measured[a],measured[b])),measured[a]@measured[b]))
           for a,b in ((1,7),(3,5))]
    error=max(proof.get('held_px',0),proof.get('rms_px',0)) if proof['kind']=='Local catalogue solve' else None
    return dict(inverse=inverse.tolist(),origin=origin.tolist(),terms=terms,width=width,height=height,
                measured=dict(ra_hours=ra*12/math.pi,dec_degrees=math.degrees(dec),spans_deg=spans,
                              pa_deg=angle,parity=int(-np.sign(np.linalg.det(face))),
                              registration=proof,error_sample_px=error,sip=bool(wcs.sip)))


def pack_mask(mask):
    return base64.b64encode(np.packbits(mask,axis=None).tobytes()).decode('ascii')


def unpack_mask(encoded, shape):
    bits=np.frombuffer(base64.b64decode(encoded),dtype=np.uint8)
    return np.unpackbits(bits,count=math.prod(shape)).reshape(shape).astype(bool)


def source_geometry(data, registration=None):
    """Extract a reusable WCS/mask product. Never mutate pixel data."""
    from astropy.io import fits
    with fits.open(BytesIO(data),memmap=False,do_not_scale_image_data=True) as hdus:
        try:
            hdus[32]
        except IndexError:
            pass
        else:
            raise ValueError('Coverage supports FITS with at most 32 HDUs.')
        hdu=hdus[registration['hdu']] if registration else image_hdu(hdus)
        width,height,_=image_shape(hdu,len(data))
        if not all(hdu.header.get(key) is None or check()==1 for key,check in (
                ('CHECKSUM',hdu.verify_checksum),('DATASUM',hdu.verify_datasum))):
            raise ValueError('The FITS image checksum did not verify.')
        header=fits.Header.fromstring(registration['header'],sep='\n') if registration else hdu.header
        proof=registration['proof'] if registration else {'kind':'FITS WCS'}
        result=wcs_model(celestial_wcs(header),width,height,proof)
        raw=hdu.data
        blank=hdu.header.get('BLANK')
        mask=coverage_mask(hdus,width,height,len(data))
        starts=np.arange(0,width,TILE)
        shape=((height+TILE-1)//TILE,len(starts))
        all_valid=np.empty(shape,dtype=bool)
        any_valid=np.empty_like(all_valid)
        for start in range(0,height,256):
            stop=min(height,start+256)
            pixels=raw[...,start:stop,:]
            valid=np.isfinite(pixels)
            if blank is not None and hdu.header['BITPIX']>0:
                valid &= pixels!=blank
            if raw.ndim==3:
                valid=valid.all(axis=0)
            if mask is not None:
                valid &= coverage_valid_rows(mask,start,stop)
            rows=np.arange(0,stop-start,TILE)
            rows_out=slice(start//TILE,start//TILE+len(rows))
            all_valid[rows_out]=np.logical_and.reduceat(np.logical_and.reduceat(valid,rows,axis=0),starts,axis=1)
            any_valid[rows_out]=np.logical_or.reduceat(np.logical_or.reduceat(valid,rows,axis=0),starts,axis=1)
        result['measured']['support']='FITS coverage mask and valid pixels' if mask is not None else 'Valid pixels in the declared raster'
        result.update(mask_shape=list(all_valid.shape),valid_all=pack_mask(all_valid),valid_any=pack_mask(any_valid))
        return result


def cells(frame, bounds):
    x0,y0,x1,y1=bounds
    x,y=np.meshgrid(np.linspace(x0,x1,GRID+1),np.linspace(y0,y1,GRID+1))
    c,r,u=map(np.array,frame)
    rays_grid=c+x[:,:,None]*r+y[:,:,None]*u
    corners=np.stack([rays_grid[:-1,:-1],rays_grid[1:,:-1],rays_grid[:-1,1:],rays_grid[1:,1:]])
    # Exact solid angle per TAN cell using the rectangular antiderivative.
    term=np.arctan2(x*y,np.sqrt(1+x*x+y*y))
    solid=term[1:,1:]+term[:-1,:-1]-term[1:,:-1]-term[:-1,1:]
    return corners,solid


def inside(source, corners):
    """Return definite and possible masks. Uncertain boundary cells are explicit."""
    with np.errstate(divide='ignore',invalid='ignore',over='ignore'):
        q=corners@np.array(source['inverse']).T
        face=q[...,0]>1e-10
        all_face=face.all(axis=0)
        partial=face.any(axis=0)&~all_face
        pos=np.where(all_face[None,:,:,None],q[...,1:]/q[...,:1],0)
        qlo=pos.min(axis=0).transpose(2,0,1)-1e-6
        qhi=pos.max(axis=0).transpose(2,0,1)+1e-6
        origin=np.array(source['origin'])[:,None,None]
        low=-.5-origin
        high=np.array([source['width']-.5,source['height']-.5])[:,None,None]-origin
        lo=np.maximum(qlo,low)
        hi=np.minimum(qhi,high)
        terms=source['terms']
        if any(terms):
            lo=np.broadcast_to(low,qlo.shape).copy()
            hi=np.broadcast_to(high,qhi.shape).copy()
            for _ in range(5):
                safe=np.maximum(hi,lo)
                spans=[polynomial(poly,lo,safe) for poly in terms]
                lo=np.maximum(lo,qlo-np.array([pair[1] for pair in spans]))
                hi=np.minimum(hi,qhi-np.array([pair[0] for pair in spans]))
            # The fixed-point map must map the enclosing box into itself.
            # A small outward pad avoids a failed inclusion at a rounded endpoint.
            expanded_lo,expanded_hi=lo-.01,hi+.01
            spans=[polynomial(poly,expanded_lo,np.maximum(expanded_hi,expanded_lo)) for poly in terms]
            contained=((expanded_lo>=low)&(expanded_hi<=high)&
                        (qlo-np.array([pair[1] for pair in spans])>=expanded_lo)&
                        (qhi-np.array([pair[0] for pair in spans])<=expanded_hi)).all(axis=0)
        else:
            contained=((qlo>=low)&(qhi<=high)).all(axis=0)
        possible=(lo<=hi).all(axis=0)&all_face
        origin_edge=origin+.5
        shape=source['mask_shape']
        a=np.clip(np.floor((lo+origin_edge)/TILE),0,np.array(shape[::-1])[:,None,None]-1).astype(int)
        b=np.clip(np.floor((hi+origin_edge)/TILE),0,np.array(shape[::-1])[:,None,None]-1).astype(int)
        def tile_count(mask):
            summed=np.pad(mask.astype(np.int32),((1,0),(1,0))).cumsum(axis=0).cumsum(axis=1)
            x,y=a
            xx,yy=b+1
            return summed[yy,xx]+summed[y,x]-summed[y,xx]-summed[yy,x]
        tile_area=np.prod(b-a+1,axis=0)
        definite=possible&contained&(tile_count(unpack_mask(source['valid_all'],shape))==tile_area)
        possible &= tile_count(unpack_mask(source['valid_any'],shape))>0
        return definite,possible|partial


def bounds(record):
    camera=record['optics']
    step=math.radians(camera['arcsec_per_px']/3600)
    mosaic=record.get('mosaic')
    if mosaic:
        x,y=(math.tan(math.radians(mosaic[name])/2) for name in ('width_deg','height_deg'))
    else:
        x,y=camera['width_px']*step/2,camera['height_px']*step/2
    return (-x,-y,x,y)


def panel_bounds(record, frame, region):
    mosaic=record.get('mosaic')
    if not mosaic:
        return {record['field_id']:region}
    centre,right,up=map(np.array,frame)
    hx,hy=mosaic['certified_inner_half']
    result={}
    for panel in mosaic['panels']:
        point=np.array(basis(**panel['centre'])[0])
        x,y=(point@right)/(point@centre),(point@up)/(point@centre)
        result[panel['field_id']]=(max(region[0],x-hx),max(region[1],y-hy),min(region[2],x+hx),min(region[3],y+hy))
    return result


def fraction(pair, weight):
    total=weight.sum()
    return [float(np.clip((mask*weight).sum()/total,0,1)) for mask in pair] if total>0 else None


def runs(mask):
    result=[]
    for y,row in enumerate(mask):
        edges=np.flatnonzero(np.diff(np.r_[False,row,False]))
        result.extend([y,int(a),int(b)] for a,b in zip(edges[::2],edges[1::2]))
    return result

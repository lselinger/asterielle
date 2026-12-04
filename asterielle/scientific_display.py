# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic display of immutable scientific products; no acquisition imports.

Coverage masking, area-averaged reduction, explicit percentile/colour curves only.
No gradient model, denoising, calibration, defect removal or reconstructed detail.
"""
from collections import OrderedDict
from copy import deepcopy
from io import BytesIO
import hashlib
import json
import math
import struct
from threading import Lock
import time
import zlib
from .stacking import libraries,ProcessingError,MAX_PIXELS
from .scientific_stack import MAX_PRODUCT_BYTES

DEFAULTS=dict(version=1,mode='linked',curve='asinh',strength=2.,black=.1,white=99.9,
              coverage=.95,crop=True,reference=None,reference_confirmed=False)


def settings(value=None):
    result=deepcopy(DEFAULTS)
    if value is not None:
        if type(value) is not dict or set(value)-set(result):raise ProcessingError('Unknown display setting')
        result.update(value)
    if type(result['version']) is not int or result['version']!=1 or result['mode'] not in ('linked','independent') or result['curve'] not in ('linear','asinh'):
        raise ProcessingError('Unsupported display curve')
    for key,low,high in [('strength',.1,20),('black',0,5),('white',95,100),('coverage',.5,1)]:
        v=result[key]
        if type(v) not in (int,float) or not math.isfinite(v) or not low<=v<=high:raise ProcessingError('Display parameter exceeds its bounds')
    if type(result['crop']) is not bool or type(result['reference_confirmed']) is not bool:raise ProcessingError('Explicit display choices required')
    region=result['reference']
    if region is not None:
        if type(region) is not list or len(region)!=4 or any(type(v) is not int or not 0<=v<=8192 for v in region) or min(region[2:])<16:
            raise ProcessingError('Bounded stored-pixel reference rectangle required')
        if not result['reference_confirmed']:raise ProcessingError('A reference patch may contain real emission; explicitly acknowledge its display-only colour assumption')
    return result


def png_rgba(values,valid,provenance=None):
    np,_=libraries();h,w=valid.shape
    rgba=np.empty((h,w,4),dtype=np.uint8);rgba[:,:,:3]=np.rint(np.clip(values.transpose(1,2,0),0,1)*255).astype(np.uint8)
    rgba[:,:,3]=valid.astype(np.uint8)*255;rgba[~valid,:3]=0
    raw=b''.join(b'\0'+row.tobytes() for row in rgba)
    def chunk(kind,payload):return struct.pack('>I',len(payload))+kind+payload+struct.pack('>I',zlib.crc32(kind+payload))
    metadata=b'' if provenance is None else chunk(b'tEXt',b'OpenSeestarDisplay\0'+json.dumps(provenance,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii'))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,6,0,0,0))+metadata+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')


def safe_crop(mask):
    """Conservative central rectangle; candidate top/bottom insets, not a sky ROI.

    All retained pixels must be valid. This bounded search is a recommendation,
    not a claim of the maximum-area rectangle. Never trim >75% of the field.
    """
    np,_=libraries();h,w=mask.shape
    if mask.all():return [0,0,w,h]
    populated=mask.any(axis=1);left=np.argmax(mask,axis=1);right=w-np.argmax(mask[:,::-1],axis=1)
    # Rows with internal holes have no safe interval for this conservative search.
    good=populated&(mask.sum(axis=1)==right-left);left=np.where(good,left,w);right=np.where(good,right,0)
    best=None;area=0
    for top in sorted(set(int(h*p/100) for p in range(0,26))):
        for bottom in sorted(set(h-int(h*p/100) for p in range(0,26))):
            x0=int(left[top:bottom].max());x1=int(right[top:bottom].min());a=(bottom-top)*max(0,x1-x0)
            if a>area:best=[x0,top,x1-x0,bottom-top];area=a
    return best if area>=h*w*.25 else None


class DisplayRaster:
    def __init__(self,data):
        began=time.monotonic();np,fits=libraries()
        if type(data) is not bytes or not 2880<=len(data)<=MAX_PRODUCT_BYTES or len(data)%2880:raise ProcessingError('Bounded scientific FITS required')
        self.sha256=hashlib.sha256(data).hexdigest();self.id=self.sha256[:32]
        try:
            with fits.open(BytesIO(data),mode='readonly',memmap=False,lazy_load_hdus=False) as hdus:
                hdus.verify('exception')
                if len(hdus)!=4 or [h.name for h in hdus[1:]]!=['COVERAGE','WEIGHTS','PROVENANCE']:raise ProcessingError('Inspect a current OpenSeestar scientific stack FITS with coverage and provenance')
                header=hdus[0].header
                # Bound declared geometry before any checksum/data operation can
                # allocate an attacker-declared huge FITS plane or table.
                dims=[header.get('NAXIS2'),header.get('NAXIS1')]
                if (header.get('NAXIS') not in (2,3) or any(type(n) is not int or not 16<=n<=8192 for n in dims)
                        or math.prod(dims)>MAX_PIXELS or header['NAXIS']==3 and header.get('NAXIS3')!=3
                        or header.get('BITPIX')!=-32 or header.get('BSCALE',1)!=1 or header.get('BZERO',0)!=0):raise ProcessingError('Bounded float32 scientific geometry required')
                for extension,bits in [(hdus[1],16),(hdus[2],-32)]:
                    if extension.header.get('NAXIS')!=2 or extension.header.get('BITPIX')!=bits or [extension.header.get('NAXIS2'),extension.header.get('NAXIS1')]!=dims:raise ProcessingError('Coverage/weight geometry differs')
                table=hdus[3].header
                if table.get('NAXIS2')!=1 or not 1<=table.get('NAXIS1',0)<=4*1024*1024 or table.get('PCOUNT',0)!=0:raise ProcessingError('Bounded scientific provenance required')
                if not all(h.verify_checksum()==1 and h.verify_datasum()==1 for h in hdus):raise ProcessingError('Scientific FITS checksum failed')
                pixels=np.array(hdus[0].data,dtype=np.float64)
                colour=pixels.ndim==3 and pixels.shape[0]==3 and header.get('CTYPE3')=='RGB' and header.get('CORDER')=='RGB'
                if header['BITPIX']!=-32 or not (pixels.ndim==2 or colour) or pixels.shape[-2]*pixels.shape[-1]>MAX_PIXELS:raise ProcessingError('Supported float32 scientific scalar/RGB product required')
                if not colour:pixels=np.repeat(pixels[None,:,:],3,axis=0)
                h,w=pixels.shape[-2:];coverage=np.array(hdus['COVERAGE'].data);weights=np.array(hdus['WEIGHTS'].data)
                if coverage.shape!=(h,w) or weights.shape!=(h,w) or coverage.dtype.kind!='u' or coverage.dtype.itemsize!=2 or not np.isfinite(weights).all() or (weights<0).any():raise ProcessingError('Invalid scientific coverage/weight planes')
                valid=(coverage>0)&(weights>0)&np.isfinite(pixels).all(axis=0)
                if not np.array_equal(coverage>0,weights>0) or not np.array_equal(valid,coverage>0) or not valid.any():raise ProcessingError('Scientific coverage and finite samples disagree')
                encoded=hdus['PROVENANCE'].data['JSON'][0]
                if len(encoded)>4*1024*1024 or hashlib.sha256(encoded.encode('ascii')).hexdigest()!=header.get('PROVHASH'):raise ProcessingError('Scientific provenance hash failed')
                provenance=json.loads(encoded)
                if (header.get('ORIGIN')!='OpenSeestar' or header.get('NONGENER') is not True or provenance.get('schema_version')!=2
                        or type(provenance.get('accepted')) is not int or not 1<=provenance['accepted']<=4096
                        or provenance['accepted']!=header.get('NCOMBINE')):raise ProcessingError('Verified current scientific provenance required')
                duration=provenance.get('actual_integration_seconds')
                if duration is not None and (type(duration) not in (int,float) or not math.isfinite(duration) or duration<=0):raise ProcessingError('Invalid scientific integration metadata')
                self.maximum=int(coverage.max());self.step=max(1,math.ceil(max(h,w)/1024));self.shape=(h,w)
                self.summary=dict(id=self.id,sha256=self.sha256,width=w,height=h,colour=colour,
                    representation='Bayer-derived RGB' if colour else 'Scalar intensity',
                    calibration=header.get('CALSTAT') if header.get('CALSTAT') in ('UNCALIBRATED','CALIBRATED','BLACK LEVEL ONLY') else 'UNKNOWN',
                    accepted=provenance.get('accepted'),rejected=provenance.get('rejected'),
                    integration_seconds=provenance.get('actual_integration_seconds'),synthetic=provenance.get('input_source')=='SYNTHETIC',
                    minimum_coverage=int(coverage.min()),maximum_coverage=self.maximum,
                    scientific_rgb_percentiles=[np.percentile(p[valid],[.1,1,10,50,90,99,99.9]).tolist() for p in pixels],
                    sample_reduction='Area mean of preserved scientific product pixels; whole display cells mask if any source site is invalid/under-covered',
                    reduction_block=self.step,scientific_bytes_preserved=True,defaults=settings(),linearity_declared=header.get('LINEAR') if type(header.get('LINEAR')) is bool else None)
                # Reduction before stretching avoids the old single-sample aliasing.
                rows=np.arange(0,h,self.step);cols=np.arange(0,w,self.step)
                counts=np.minimum(self.step,h-rows)[:,None]*np.minimum(self.step,w-cols)[None,:]
                self.pixels=np.add.reduceat(np.add.reduceat(np.where(valid,pixels,0),rows,axis=1),cols,axis=2)/counts
                self.coverage=np.minimum.reduceat(np.minimum.reduceat(coverage,rows,axis=0),cols,axis=1)
                self.valid=np.logical_and.reduceat(np.logical_and.reduceat(valid,rows,axis=0),cols,axis=1)
        except ProcessingError:raise
        except (ValueError,KeyError,TypeError,IndexError,AttributeError,UnicodeError,RecursionError) as error:raise ProcessingError('Malformed scientific FITS product') from error
        self.summary['prepare_seconds']=time.monotonic()-began;self.cache=OrderedDict();self.lock=Lock();self.renders=0

    def render(self,value=None):
        requested=time.monotonic()
        config=settings(value);key=json.dumps(config,sort_keys=True,separators=(',',':'))
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key);png,info=self.cache[key];return png,dict(deepcopy(info),cache_hit=True,variant_seconds=time.monotonic()-requested)
            began=time.monotonic();np,_=libraries();self.renders+=1
            valid=self.valid&(self.coverage>=math.ceil(self.maximum*config['coverage']))
            if valid.sum()<16:raise ProcessingError('Too few adequately covered display samples')
            rectangle=safe_crop(valid);selected=rectangle if config['crop'] and rectangle else [0,0,valid.shape[1],valid.shape[0]]
            x,y,w,h=selected;mask=valid[y:y+h,x:x+w];pixels=self.pixels[:,y:y+h,x:x+w].copy();gains=np.ones(3);reference=None
            if config['reference'] is not None:
                rx,ry,rw,rh=config['reference'];height,width=self.shape
                if rx+rw>width or ry+rh>height:raise ProcessingError('Reference patch is outside the scientific image')
                x0,y0=math.ceil(rx/self.step),math.ceil(ry/self.step);x1,y1=(rx+rw)//self.step,(ry+rh)//self.step
                region_valid=valid[y0:y1,x0:x1];region=self.pixels[:,y0:y1,x0:x1]
                if region_valid.sum()<64:raise ProcessingError('Reference patch needs at least 64 adequately covered display cells')
                medians=np.median(region[:,region_valid],axis=1)
                if medians.min()<=0:raise ProcessingError('Positive reference medians required for multiplicative display colour gains')
                gains=np.median(medians)/medians
                if gains.min()<.25 or gains.max()>4:raise ProcessingError('Reference colour gains exceed conservative display bounds')
                pixels*=gains[:,None,None]
                reference=dict(rectangle_xywh=config['reference'],channel_medians=medians.tolist(),gains=gains.tolist(),
                    emission_free_verified=False,policy='Explicit display colour assumption; no spatial background or scientific subtraction')
            samples=pixels[:,mask]
            axis=1 if config['mode']=='independent' else None
            low=np.percentile(samples,config['black'],axis=axis);high=np.percentile(samples,config['white'],axis=axis)
            if config['mode']=='linked':low=np.repeat(low,3);high=np.repeat(high,3)
            normalized=np.clip((pixels-low[:,None,None])/np.maximum(high-low,1e-9)[:,None,None],0,1)
            if config['curve']=='asinh':
                a=config['strength']
                if config['mode']=='linked':
                    driver=normalized.max(axis=0);factor=np.divide(np.arcsinh(a*driver),driver*np.arcsinh(a),out=np.ones_like(driver),where=driver>0);normalized*=factor
                else:normalized=np.arcsinh(a*normalized)/np.arcsinh(a)
            normalized[:,~mask]=0
            bins,_=np.histogram(self.pixels[:,y:y+h,x:x+w].mean(axis=0)[mask],bins=64)
            def native(box):
                bx,by,bw,bh=box;return [bx*self.step,by*self.step,min(self.shape[1],(bx+bw)*self.step)-bx*self.step,min(self.shape[0],(by+bh)*self.step)-by*self.step]
            info=dict(settings=config,source_sha256=self.sha256,display_width=w,display_height=h,
                crop_xywh=native(selected),recommended_crop_xywh=native(rectangle) if rectangle else None,
                retained_field_fraction=w*h/self.valid.size,masked_display_pixels=int((~mask).sum()),coverage_threshold=math.ceil(self.maximum*config['coverage']),
                excluded_display_cells=int((~valid).sum()),display_low=low.tolist(),display_high=high.tolist(),reference=reference,
                clipped_low_fraction=[float((p[mask]<=lo).mean()) for p,lo in zip(pixels,low)],
                clipped_high_fraction=[float((p[mask]>=hi).mean()) for p,hi in zip(pixels,high)],histogram=dict(bins=bins.tolist(),source='Linear area-mean samples in the displayed crop, before stretch or colour gains',unit='ADU'),
                display_channel_medians=[float(np.median(p[mask])) for p in normalized],
                policy='Display only; original/stack FITS unchanged. No gradient extraction, denoising or invented pixels. Independent curves alter colour relationships.',
                cache_hit=False)
            info['png_provenance']=dict(version=1,source_sha256=self.sha256,settings=config,crop_xywh=info['crop_xywh'],reduction_block=self.step,
                minimum_coverage_count=info['coverage_threshold'],reference=reference,scientific_data_changed=False,
                policy='Display-only area means, coverage mask and explicit curves; not colour calibration')
            png=png_rgba(normalized,mask,info['png_provenance']);info['render_seconds']=time.monotonic()-began;info['variant_seconds']=info['render_seconds']
            self.cache[key]=(png,deepcopy(info))
            while len(self.cache)>12:self.cache.popitem(last=False)
            return png,info


class DisplayCache:
    """At most two reduced rasters, each twelve preview variants; never FITS bytes."""
    def __init__(self):self.sources=OrderedDict();self.lock=Lock()
    def add(self,data):
        if not self.lock.acquire(blocking=False):raise RuntimeError('Another display file is being prepared; retry this local view after it finishes')
        try:
            digest=hashlib.sha256(data).hexdigest();key=digest[:32]
            if key in self.sources and self.sources[key].sha256!=digest:raise ProcessingError('Display identity collision; source remains unchanged')
            if key not in self.sources:self.sources[key]=DisplayRaster(data)
            self.sources.move_to_end(key)
            while len(self.sources)>2:self.sources.popitem(last=False)
            return deepcopy(self.sources[key].summary)
        finally:self.lock.release()
    def get(self,key):
        with self.lock:
            if key not in self.sources:raise KeyError('Display cache expired; select the same saved FITS again')
            self.sources.move_to_end(key);return self.sources[key]

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Append-only, deterministic scientific integration with replayable originals.

Uniform or bounded global inverse-noise weights. Frame-level rejection only;
this is explicitly not sigma clipping or pixel outlier rejection.
"""
from copy import deepcopy
from io import BytesIO
import hashlib
import json

from . import scientific as science
from .stacking import libraries,ProcessingError,detect_stars,register,MAX_FRAMES,MAX_PIXELS

MAX_PRODUCT_BYTES=MAX_PIXELS*18+262144


def signature(sensor,representation):
    fields=('CAMNUM','INSTRUME','SENSORID','GAIN','OFFSET','READMODE','EXPTIME','REQEXPT','XBINNING','YBINNING',
            'XPIXSZ','YPIXSZ','ROWORDER','ORIGSRC','FILTER','OPTICID','XORGSUBF','YORGSUBF','LINEAR','BUNIT','BLACKLEV','BLKLEVEL','BLACKSUB')
    return sensor.pixels.shape,representation,sensor.cfa['state'],sensor.cfa['pattern'],tuple((k,sensor.metadata[k]) for k in fields)


def warp(pixels,valid,transform,check):
    """One inverse transform for every channel; strict valid bilinear footprint."""
    np,_=libraries();h,w=valid.shape
    rotation=np.array(transform['rotation']);translation=np.array(transform['translation'])
    output=np.zeros_like(pixels);mask=np.zeros_like(valid)
    for first in range(0,h,64):
        check();yy,xx=np.mgrid[first:min(first+64,h),:w]
        coordinates=(np.stack((xx,yy),axis=-1)-translation) @ np.linalg.inv(rotation).T
        x,y=coordinates[...,0],coordinates[...,1];ix=np.floor(x).astype(int);iy=np.floor(y).astype(int)
        good=(ix>=0)&(iy>=0)&(ix<w-1)&(iy<h-1)
        ix,iy=np.clip(ix,0,w-2),np.clip(iy,0,h-2);fx,fy=x-ix,y-iy
        good&=valid[iy,ix]&valid[iy,ix+1]&valid[iy+1,ix]&valid[iy+1,ix+1]
        mask[first:first+len(yy)]=good
        if pixels.ndim==2:
            output[first:first+len(yy)]=((1-fx)*(1-fy)*pixels[iy,ix]+fx*(1-fy)*pixels[iy,ix+1]+(1-fx)*fy*pixels[iy+1,ix]+fx*fy*pixels[iy+1,ix+1])
        else:
            output[:,first:first+len(yy)]=((1-fx)*(1-fy)*pixels[:,iy,ix]+fx*(1-fy)*pixels[:,iy,ix+1]+(1-fx)*fy*pixels[:,iy+1,ix]+fx*fy*pixels[:,iy+1,ix+1])
    return output,mask


class Integration:
    """In-memory sums; durable owner commits products and replays inputs on restart."""
    def __init__(self,settings=None,*,masters=None,frame_limit=MAX_FRAMES,registration=None,cfa_qualification=None):
        self.settings=science.recipe(settings);self.masters=masters or {}
        if type(frame_limit) is not int or not 1<=frame_limit<=4096:raise ProcessingError('Bounded offline integration limit required')
        self.frame_limit=frame_limit;self.registration=dict(registration or {});self.cfa_qualification=cfa_qualification
        if set(self.registration)-{'max_rotation_degrees','brightest','robust','model','minimum_fraction','minimum_matches','catalogue_size'}:raise ProcessingError('Unknown measured-registration setting')
        expected={key for key,value in self.settings['calibration'].items() if value is not None}
        if set(self.masters)!=expected:raise ProcessingError('Every selected calibration master must be verified before processing')
        self.records=[];self.ids=set();self.hashes=set();self.reference=None;self.quality=None
        self.total=None;self.weights=None;self.coverage=None;self.actual=[];self.requested=[]
        self.tainted=False

    def add(self,identifier,data,*,check=lambda:None):
        if self.tainted:raise ProcessingError('Interrupted numerical job requires replay from preserved originals')
        if identifier in self.ids:raise ProcessingError('Frame identity already processed; duplicate dispatch refused')
        if len(self.records)>=self.frame_limit:raise ProcessingError('Integration frame limit reached')
        try:return self._add(identifier,data,check=check)
        except BaseException:
            self.tainted=True;raise

    def _add(self,identifier,data,*,check):
        np,_=libraries();check()
        if identifier in self.ids:raise ProcessingError('Frame identity already processed; duplicate dispatch refused')
        if len(self.records)>=self.frame_limit:raise ProcessingError('Integration frame limit reached')
        self.ids.add(identifier);record=dict(id=identifier,state='rejected')
        try:
            raw=science.read_sensor(data);record.update(sha256=raw.sha256,pixel_sha256=raw.pixel_sha256,cfa=raw.cfa)
            if self.cfa_qualification is not None:raw=self.cfa_qualification.resolve(raw);record['cfa']=raw.cfa
            if raw.pixel_sha256 in self.hashes:raise ProcessingError('Duplicate original sensor content')
            self.hashes.add(raw.pixel_sha256)
            pixels,valid,calibration=science.calibrate(raw,self.masters,self.settings)
            record['calibration']=calibration
            calibrated_sites=int(valid.sum())
            mode=self.settings['colour']
            if raw.metadata['LINEAR'] is False:
                if mode in ('rgb','superpixel'):raise ProcessingError('Explicitly nonlinear sensor samples cannot enter scientific colour reconstruction')
                mode='scalar'
            pixels,valid,representation,reconstruction=science.reconstruct(pixels,valid,raw.cfa,mode)
            if raw.metadata['LINEAR'] is False:reconstruction['unsupported_reason']='FITS declares nonlinear samples; raw scalar fallback retained'
            if calibration['inputs'] and representation in ('raw scalar intensity','2x2 CFA scalar mean'):
                representation='calibrated '+('scalar intensity' if representation=='raw scalar intensity' else representation)
            record['reconstruction']=reconstruction
            record['sample_domains']=dict(original_measured_samples=int(raw.pixels.size),
                calibrated_sensor_sites=calibrated_sites if calibration['inputs'] else 0,corrected_sensor_sites=calibration['corrected_samples'],
                interpolated_channel_values=reconstruction.get('interpolated_channel_samples',0),
                site_values='calibrated/corrected' if calibration['inputs'] else 'original scalar counts')
            schema=signature(raw,representation)
            if self.reference is not None and schema!=self.reference['signature']:raise ProcessingError('Sensor, exposure, provenance or representation differs from reference')
            gray=pixels.mean(axis=0) if pixels.ndim==3 else pixels
            gray=np.where(valid,gray,np.median(gray[valid]))
            detection={'max_stars':self.registration['catalogue_size']} if 'catalogue_size' in self.registration else {}
            quality=detect_stars(gray,encoding_ceiling=None,**detection)
            record['quality']={k:v for k,v in quality.items() if k!='stars'}
            is_reference=self.reference is None
            if is_reference:
                transform=dict(rotation=[[1.,0.],[0.,1.]],translation=[0.,0.],matched_stars=quality['star_count'],rms_pixels=0.,rotation_degrees=0.)
                aligned,mask=pixels,valid
                reference=dict(signature=schema,metadata=raw.metadata,cfa=raw.cfa,representation=representation)
                weight=1.
            else:
                if quality['median_fwhm']>self.quality['median_fwhm']*1.8:raise ProcessingError('Stellar widths exceed 1.8 times reference')
                if quality['noise']>self.quality['noise']*3:raise ProcessingError('Background noise exceeds three times reference')
                transform=register(self.quality,quality,valid.shape,**{k:v for k,v in self.registration.items() if k!='catalogue_size'})
                aligned,mask=warp(pixels,valid,transform,check)
                if mask.mean()<.6:raise ProcessingError('Fewer than 60 percent valid registered output pixels')
                weight=1. if self.settings['weighting']=='uniform' else float(np.clip((self.quality['noise']/quality['noise'])**2,.25,4.))
            check()  # No mutation of numerical sums before every failure-prone stage completes.
            if self.reference is None:
                self.reference=reference;self.quality=quality
                self.total=np.zeros_like(pixels);self.weights=np.zeros(valid.shape,dtype=np.float64);self.coverage=np.zeros(valid.shape,dtype=np.uint16)
            contribution=np.where(mask,aligned,0)*weight
            self.total+=contribution;self.weights+=mask*weight;self.coverage+=mask.astype(np.uint16)
            self.actual.append(raw.metadata['EXPTIME']);self.requested.append(raw.metadata['REQEXPT'])
            record.update(state='accepted',registration=transform,weight=weight)
            record['sample_domains']['registration_resampled_values']=0 if is_reference else int(mask.sum())*(3 if pixels.ndim==3 else 1)
        except ProcessingError as error:record['reason']=str(error)
        self.records.append(record)
        return deepcopy(record)

    def report(self):
        accepted=sum(f['state']=='accepted' for f in self.records)
        value=dict(schema_version=2,algorithm='linear-cfa-calibrated-affine-v3' if self.registration.get('model')=='affine' else 'linear-cfa-calibrated-rigid-v2',frames=deepcopy(self.records),accepted=accepted,
                   rejected=len(self.records)-accepted,combined=accepted>=2,recipe=deepcopy(self.settings),
                   actual_integration_seconds=sum(self.actual) if self.actual and all(v is not None for v in self.actual) else None,
                   requested_integration_seconds=sum(self.requested) if self.requested and all(v is not None for v in self.requested) else None,
                   rejection='frame quality and compatibility only; no per-pixel sigma clipping',
                   weight_method=self.settings['weighting'],calibration=[dict(role=k,id=self.settings['calibration'][k],sha256=v.sha256) for k,v in sorted(self.masters.items())])
        value['quality_limits']=dict(maximum_fwhm_ratio=1.8,maximum_noise_ratio=3,minimum_matches=6,
            maximum_rms_pixels=.8,maximum_rotation_degrees=10,minimum_valid_footprint=.6,
            minimum_calibrated_valid_fraction=.9,flat_response_range=[.1,10],maximum_corrected_fraction=.01)
        value['quality_limits']['dark_temperature_tolerance_celsius']=.5
        value['registration_settings']=dict(self.registration)
        value['quality_limits'].update(minimum_matches=max(12 if self.registration.get('model')=='affine' else 6,self.registration.get('minimum_matches',6)),
            minimum_match_fraction=self.registration.get('minimum_fraction',.5),maximum_rotation_degrees=self.registration.get('max_rotation_degrees',10),
            displacement_basis='image center',affine_axis_scale_bounds=[.98,1.02] if self.registration.get('model')=='affine' else None)
        if self.cfa_qualification is not None:value['cfa_qualification']=self.cfa_qualification.summary()
        if self.reference:
            value.update(width=self.weights.shape[1],height=self.weights.shape[0],representation=self.reference['representation'],
                         input_source=self.reference['metadata']['ORIGSRC'] or 'UNKNOWN',cfa=self.reference['cfa'],
                         minimum_coverage=int(self.coverage.min()),maximum_coverage=int(self.coverage.max()))
            value['sensor_evidence']={k:self.reference['metadata'][k] for k in ('SENSORBT','XPIXSZ','YPIXSZ','BLACKLEV','BLKLEVEL','LINEAR','EXPTIME','REQEXPT')}
            value['compatibility']=dict(unknown_fields=[key for key in ('SENSORID','CAMNUM','GAIN','OFFSET','EXPTIME','READMODE','XBINNING','YBINNING','XORGSUBF','YORGSUBF') if self.reference['metadata'][key] is None],
                basis='Equal available metadata and measured-star registration; missing facts remain unknown')
        return value

    def product(self,*,redact_identifiers=False):
        if self.tainted:raise ProcessingError('Interrupted numerical job requires replay from preserved originals')
        np,fits=libraries();report=self.report()
        if self.reference is None:return None,report
        denominator=self.weights if self.total.ndim==2 else self.weights[None,:,:]
        mean=np.divide(self.total,denominator,out=np.full_like(self.total,np.nan),where=denominator>0).astype(np.float32)
        header=fits.Header();header['ORIGIN']='OpenSeestar';header['PIPEVER']=3 if self.registration.get('model')=='affine' else 2;header['NCOMBINE']=report['accepted']
        header['COMBMETH']='WEIGHTED MEAN';header['WEIGHT']=self.settings['weighting'];header['REGMETH']='STELLAR AFFINE' if self.registration.get('model')=='affine' else 'STELLAR RIGID'
        header['DATAMODE']=report['representation'];header['BUNIT']='ADU';header['ORIGSRC']=report['input_source']
        header['CALSTAT']='CALIBRATED' if self.masters else 'BLACK LEVEL ONLY' if self.settings['black_level']=='metadata' else 'UNCALIBRATED'
        header['INTERPOL']='BILINEAR';header['CLIPPING']='NONE';header['NONGENER']=True
        header['CFASTATE']=self.reference['cfa']['state']
        if mean.ndim==3:header['CTYPE3']='RGB';header['CORDER']='RGB';header['DEMOSAIC']='BILINEAR'
        if self.reference['metadata']['LINEAR'] is not None:header['LINEAR']=self.reference['metadata']['LINEAR']
        for key in ('CAMNUM','INSTRUME','GAIN','OFFSET','XPIXSZ','YPIXSZ','ROWORDER','FILTER'):
            if redact_identifiers and key=='INSTRUME':continue
            if self.reference['metadata'].get(key) is not None:header[key]=self.reference['metadata'][key]
        if self.settings['colour']=='superpixel':
            for key in ('XPIXSZ','YPIXSZ'):
                if key in header:header[key]*=2
        if report['actual_integration_seconds'] is not None:header['TOTEXP']=report['actual_integration_seconds']
        if report['requested_integration_seconds'] is not None:header['REQINT']=report['requested_integration_seconds']
        provenance=json.dumps(report,sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii')
        header['PROVHASH']=hashlib.sha256(provenance).hexdigest()
        header.add_history('Measured originals unchanged. Derived calibrated/interpolated/integrated ADU.')
        header.add_history('RGB channels share one measured-star transform. No colour balance or WCS.')
        header.add_history('NaN denotes no valid samples. COVERAGE=count; WEIGHTS=relative sum of weights.')
        header.add_history('No generative processing, dark scaling or sigma clipping. See PROVENANCE JSON.')
        hdus=fits.HDUList([fits.PrimaryHDU(mean,header),fits.ImageHDU(self.coverage,name='COVERAGE'),
                          fits.ImageHDU(self.weights.astype(np.float32),name='WEIGHTS'),
                          fits.BinTableHDU.from_columns([fits.Column(name='JSON',format=str(len(provenance))+'A',array=[provenance.decode('ascii')])],name='PROVENANCE')])
        for hdu in hdus:hdu.add_checksum(when='OpenSeestar deterministic product')
        output=BytesIO();hdus.writeto(output);data=output.getvalue()
        if len(data)>MAX_PRODUCT_BYTES:raise ProcessingError('Scientific product exceeds size limit')
        report['sha256']=hashlib.sha256(data).hexdigest()
        return data,report


def process(sources,settings=None,*,masters=None,check=lambda:None):
    integration=Integration(settings,masters=masters)
    for source in sources:integration.add(source['id'],source['load'](),check=check)
    return integration.product()

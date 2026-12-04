# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline, read-only saved-light qualification. Never imports a device service.

Reports use logical input ordinals/hashes and an explicit safe metadata allowlist.
Original headers (including site coordinates/device identifiers) are not serialized.
"""
from collections import Counter
from io import BytesIO
import argparse
import ctypes
import ctypes.util
import hashlib
import heapq
import json
import os
from pathlib import Path
import resource
import stat
import time

from . import scientific as science
from . import stacking
from .cfa_qualification import StoredCfaQualification
from .scientific_stack import Integration

REGISTRATION=dict(brightest=30,robust=True,model='affine',minimum_fraction=.25,minimum_matches=20,catalogue_size=120)
SAFE_FIELDS=('BAYERPAT','EXPTIME','EXPOSURE','GAIN','NAXIS1','NAXIS2','BITPIX','BZERO','BSCALE','FILTER','IMAGETYP',
             'XBINNING','YBINNING','XPIXSZ','YPIXSZ','XORGSUBF','YORGSUBF','ROWORDER','XBAYROFF','YBAYROFF',
             'BLACKLEV','BLKLEVEL','LINEAR','CALSTAT','BIASSUB','DARKSUB','FLATCOR','BIAS','FOCALLEN','EQMODE','WIDECAM','FOCUSPOS')


def digest(path):
    value=hashlib.sha256()
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise ValueError('Regular read-only FITS required')
        for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
    return value.hexdigest()


def read_original(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 2880<=info.st_size<=science.MAX_INPUT_BYTES:raise ValueError('Original FITS exceeds bounded file limits')
        with os.fdopen(fd,'rb',closefd=False) as stream:data=stream.read(science.MAX_INPUT_BYTES+1)
        if len(data)!=info.st_size:raise ValueError('Original size changed during read')
        return data
    finally:os.close(fd)


def save(path,data):
    """New artifacts only; an earlier qualification result is never overwritten."""
    encoded=json.dumps(data,indent=2,allow_nan=False).encode()+b'\n' if not isinstance(data,bytes) else data
    with path.open('xb') as stream:stream.write(encoded);stream.flush();os.fsync(stream.fileno())


def spread_order(count):
    if count==1:return [0]
    result=[0,count-1];queue=[(-(count-1),0,count-1)]
    while queue:
        _,low,high=heapq.heappop(queue)
        if high-low<=1:continue
        middle=(low+high)//2;result.append(middle)
        for a,b in ((low,middle),(middle,high)):
            if b-a>1:heapq.heappush(queue,(-(b-a),a,b))
    return result


def inventory(paths):
    np,fits=stacking.libraries();values={key:Counter() for key in SAFE_FIELDS};items=[];ceiling=[];checksums=0
    for index,path in enumerate(paths):
        data=read_original(path)
        with fits.open(BytesIO(data),memmap=False) as hdus:
            hdus.verify('exception')
            if len(hdus)!=1:raise ValueError('Original is not a single primary light')
            h=hdus[0].header;pixels=hdus[0].data
            for key in SAFE_FIELDS:values[key][json.dumps(h.get(key))]+=1
            if str(h.get('IMAGETYP','')).upper() not in ('LIGHT','LIGHT FRAME','OBJECT','SCIENCE'):raise ValueError('Dataset contains a non-light input')
            if h.get('CHECKSUM') is not None:
                if hdus[0].verify_checksum()!=1:raise ValueError('Source FITS checksum failed')
                checksums+=1
            if 'DATASUM' in h and hdus[0].verify_datasum()!=1:raise ValueError('Source FITS datasum failed')
            item=dict(index=index,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data),minimum=int(pixels.min()),maximum=int(pixels.max()),
                      median=float(np.median(pixels)),zero_pixels=int((pixels==0).sum()),encoding_ceiling_pixels=int((pixels==65535).sum()))
            items.append(item);ceiling.append(item['encoding_ceiling_pixels'])
    return dict(schema_version=1,count=len(items),files=items,safe_header_values={k:[dict(value=json.loads(v),count=n) for v,n in counts.items()] for k,counts in values.items()},
                input_checksums_present=checksums,checksum_absence='Byte hashes and FITS structure establish this read; no absent acquisition checksum is claimed',
                calibration_masters_selected=False,black_level_policy='preserved; BIAS tag is not interpreted',protected_metadata_serialized=False)


def aperture(image,x,y,radius=8,inner=11,outer=15):
    np,_=stacking.libraries();x0,y0=int(round(x)),int(round(y))
    if x0<outer or y0<outer or x0+outer>=image.shape[-1] or y0+outer>=image.shape[-2]:return None
    yy,xx=np.mgrid[y0-outer:y0+outer+1,x0-outer:x0+outer+1];distance=(xx-x)**2+(yy-y)**2
    patch=image[:,y0-outer:y0+outer+1,x0-outer:x0+outer+1]
    inside=distance<=radius**2;ring=(distance>=inner**2)&(distance<=outer**2)
    return (patch[:,inside]-np.median(patch[:,ring],axis=1)[:,None]).sum(axis=1)


def chromatic_comparison(sensor,reference,*,patterns=('GRBG','BGGR','RGGB','GBRG')):
    """Independent annular-background aperture colours, not pixel equality/WB."""
    np,_=stacking.libraries()
    declared=science.cfa_layout(dict(sensor.metadata,CFAORIG='STORED'),sensor.pixels.shape)
    trial,_,_,_=science.reconstruct(sensor.pixels,sensor.valid,declared)
    quality=stacking.detect_stars(trial.mean(axis=0),encoding_ceiling=None,max_stars=120)
    ref_quality=stacking.detect_stars(reference.mean(axis=0),encoding_ceiling=None,max_stars=120)
    parameters={k:v for k,v in REGISTRATION.items() if k!='catalogue_size'}
    transform=stacking.register(ref_quality,quality,reference.shape[-2:],**parameters)
    matrix=np.array(transform['rotation']);shift=np.array(transform['translation']);positions=[];ref_flux=[]
    for star in quality['stars']:
        x,y=star['x'],star['y'];px,py=np.array([x,y]) @ matrix.T+shift
        if min(x,y)<16 or x>=sensor.pixels.shape[1]-16 or y>=sensor.pixels.shape[0]-16:continue
        if sensor.pixels[int(y)-8:int(y)+9,int(x)-8:int(x)+9].max()>=65535:continue
        value=aperture(reference,px,py)
        if value is not None and value.min()>0:positions.append((x,y));ref_flux.append(value)
    ref_flux=np.array(ref_flux);metrics={}
    if len(positions)<20:raise ValueError('Insufficient unsaturated stars for independent CFA comparison')
    for pattern in patterns:
        layout=science.cfa_layout(dict(sensor.metadata,BAYERPAT=pattern,CFAORIG='STORED'),sensor.pixels.shape)
        image,_,_,_=science.reconstruct(sensor.pixels,sensor.valid,layout)
        flux=np.array([aperture(image,x,y) for x,y in positions]);valid=(flux.min(axis=1)>0)&(ref_flux.min(axis=1)>0)
        difference=np.log(flux[valid][:,[0,2]]/flux[valid][:,[1]])-np.log(ref_flux[valid][:,[0,2]]/ref_flux[valid][:,[1]])
        residual=difference-np.median(difference,axis=0);scatter=1.4826*np.median(np.abs(residual),axis=0)
        metrics[pattern]=dict(stars=int(valid.sum()),chromatic_log_ratio_mad=scatter.tolist(),score=float(scatter.mean()),
                             channel_flux_pearson=[float(np.corrcoef(flux[valid,i],ref_flux[valid,i])[0,1]) for i in range(3)])
    return dict(transform=transform,candidates=metrics,method='radius-8 aperture minus radius-11-to-15 annular median; chromatic offsets fitted for comparison only')


def cfitsio_check(path):
    """Independent reader/checksum verification, all primary pixels, bounded tiles."""
    np,fits=stacking.libraries();library=ctypes.util.find_library('cfitsio')
    if not library:return dict(available=False,reason='Independent CFITSIO shared library unavailable')
    lib=ctypes.CDLL(library);pointer=ctypes.c_void_p();status=ctypes.c_int()
    lib.ffopen.argtypes=[ctypes.POINTER(ctypes.c_void_p),ctypes.c_char_p,ctypes.c_int,ctypes.POINTER(ctypes.c_int)]
    lib.ffgpv.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_longlong,ctypes.c_longlong,ctypes.c_void_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_int),ctypes.POINTER(ctypes.c_int)]
    lib.ffvcks.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_int),ctypes.POINTER(ctypes.c_int),ctypes.POINTER(ctypes.c_int)]
    lib.ffclos.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_int)]
    lib.ffopen(ctypes.byref(pointer),os.fsencode(path),0,ctypes.byref(status))
    if status.value:raise ValueError('Independent FITS open failed')
    try:
        with fits.open(path,mode='readonly',memmap=True) as hdus:
            values=hdus[0].data.ravel();dtype=values.dtype
            code=42 if dtype.kind=='f' else 20
            output_dtype=np.float32 if dtype.kind=='f' else np.uint16
            for start in range(0,values.size,262144):
                length=min(262144,values.size-start);array=np.empty(length,dtype=output_dtype);any_null=ctypes.c_int()
                lib.ffgpv(pointer,code,start+1,length,None,array.ctypes.data,ctypes.byref(any_null),ctypes.byref(status))
                if status.value or not np.array_equal(array,values[start:start+length],equal_nan=True):raise ValueError('Independent FITS pixel round-trip failed')
            data_ok=ctypes.c_int();hdu_ok=ctypes.c_int();lib.ffvcks(pointer,ctypes.byref(data_ok),ctypes.byref(hdu_ok),ctypes.byref(status))
            if status.value:raise ValueError('Independent FITS checksum read failed')
            if data_ok.value!=1 or hdu_ok.value!=1:raise ValueError('Independent FITS checksum validation failed')
            return dict(available=True,all_primary_samples_exact=True,samples=int(values.size),data_checksum=data_ok.value,hdu_checksum=hdu_ok.value)
    finally:lib.ffclos(pointer,ctypes.byref(status))


def measured_rgb_sample(raw,x,y,pattern):
    """Scalar implementation for independent trace checks, no pipeline interpolation."""
    values=[]
    for colour in 'RGB':
        if pattern[2*(y%2)+x%2]==colour:values.append(float(raw[y,x]));continue
        total=0.;weight=0
        for dy in (-1,0,1):
            for dx in (-1,0,1):
                if 0<=y+dy<raw.shape[0] and 0<=x+dx<raw.shape[1] and pattern[2*((y+dy)%2)+(x+dx)%2]==colour:
                    w=(2 if dy==0 else 1)*(2 if dx==0 else 1);total+=float(raw[y+dy,x+dx])*w;weight+=w
        values.append(total/weight)
    return values


def trace_contribution(raw,point,transform,pattern):
    np,_=stacking.libraries()
    if transform.get('model') is None and transform['translation']==[0.,0.]:return measured_rgb_sample(raw,*point,pattern)
    xy=np.linalg.solve(np.array(transform['rotation']),np.array(point)-np.array(transform['translation']))
    x,y=int(np.floor(xy[0])),int(np.floor(xy[1]));fx,fy=xy-[x,y]
    if x<0 or y<0 or x>=raw.shape[1]-1 or y>=raw.shape[0]-1:return None
    a,b,c,d=[np.array(measured_rgb_sample(raw,x+dx,y+dy,pattern)) for dx,dy in ((0,0),(1,0),(0,1),(1,1))]
    return ((1-fx)*(1-fy)*a+fx*(1-fy)*b+(1-fx)*fy*c+fx*fy*d).tolist()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir',required=True,type=Path);parser.add_argument('--reference',required=True,type=Path)
    parser.add_argument('--output-dir',required=True,type=Path);parser.add_argument('--counts',default='20,100,376')
    parser.add_argument('--reuse-evidence',type=Path);parser.add_argument('--pause-after',type=int)
    args=parser.parse_args(argv);counts=sorted(set(int(value) for value in args.counts.split(',')))
    paths=sorted(p for p in args.input_dir.iterdir() if p.suffix.lower() in ('.fit','.fits','.fts'))
    if not paths or max(counts)>len(paths) or min(counts)<1 or max(counts)>4096:raise ValueError('Bounded available source counts required')
    if args.input_dir.resolve() in (args.output_dir.resolve(),*args.output_dir.resolve().parents):raise ValueError('Outputs must be outside the read-only light directory')
    args.output_dir.mkdir(mode=0o700,parents=True,exist_ok=False)
    np,fits=stacking.libraries();start=time.monotonic();print('Inspecting and hashing saved lights',flush=True)
    if args.reuse_evidence:
        surveyed=json.loads((args.reuse_evidence/'inventory.json').read_text())
        if len(paths)!=surveyed['count'] or any(digest(path)!=item['sha256'] for path,item in zip(paths,surveyed['files'])):raise ValueError('Existing qualification inventory no longer matches original files')
    else:surveyed=inventory(paths)
    save(args.output_dir/'inventory.json',surveyed)
    reference_hash=digest(args.reference)
    with fits.open(args.reference,mode='readonly',memmap=True) as hdus:
        header=hdus[0].header
        if hdus[0].data.ndim!=3 or hdus[0].data.shape[0]!=3:raise ValueError('Independent reference must contain three RGB planes')
        scale=float(surveyed['safe_header_values']['XPIXSZ'][0]['value'])/float(header['XPIXSZ'])
        if abs(scale-round(scale))>1e-4 or not 1<=scale<=4:raise ValueError('Reference scale requires explicit supported integer-grid comparison')
        step=int(round(scale));reference=np.array(hdus[0].data[:,::step,::step],dtype=np.float32,copy=True)
        if reference.max()<=1:reference*=65535
        history=' '.join(str(v) for v in header.get('HISTORY',[])).lower()
        reference_info=dict(sha256=reference_hash,shape=list(hdus[0].shape),comparison_stride=step,software=str(header.get('PROGRAM','unknown')),
                            processing=dict(winsorized_sigma_clipping='winsorized' in history,additive_scaling_normalization='additive+scaling' in history,equalized_rgb='equalized rgb' in history),
                            calibration_semantics='not inferred from reference or filenames')
    # Reflection is a comparison-coordinate operation, never applied to raw inputs.
    reference=reference[:,::-1,:];reference_info['comparison_reflection']='Y; native science output retains native stored orientation'
    comparisons=[];phase_details=[]
    if args.reuse_evidence:
        prior=json.loads((args.reuse_evidence/'cfa-evidence.json').read_text())
        if prior['reference']['sha256']!=reference_hash:raise ValueError('Independent reference changed')
        comparisons=prior['qualification']['comparisons'];phase_details=prior['comparisons']
    else:
        for index in sorted({0,len(paths)//2,len(paths)-1}):
            sensor=science.read_sensor(read_original(paths[index]));result=chromatic_comparison(sensor,reference)
            phase_details.append(dict(index=index,input_sha256=sensor.sha256,**result))
            comparisons.append(dict(input_sha256=sensor.sha256,stars=min(v['stars'] for v in result['candidates'].values()),scores={k:v['score'] for k,v in result['candidates'].items()}))
            print('Independent phase comparison complete',index,{k:round(v['score'],4) for k,v in result['candidates'].items()},flush=True)
    patterns=surveyed['safe_header_values']['BAYERPAT']
    if len(patterns)!=1:raise ValueError('Qualification requires one consistent declared Bayer pattern')
    authority=StoredCfaQualification(patterns[0]['value'],frozenset(f['sha256'] for f in surveyed['files']),reference_hash,tuple(comparisons))
    save(args.output_dir/'cfa-evidence.json',dict(reference=reference_info,comparisons=phase_details,qualification=authority.summary()))
    settings=science.recipe();settings['colour']='rgb'
    integration=Integration(settings,frame_limit=max(counts),registration=REGISTRATION,cfa_qualification=authority)
    width=surveyed['safe_header_values']['NAXIS1'][0]['value'];height=surveyed['safe_header_values']['NAXIS2'][0]['value']
    trace_points=[(width//2,height//2),(width//3,height//3),(width*2//3,height*2//3)];trace_sums=np.zeros((3,3));trace_counts=np.zeros(3)
    order=spread_order(len(paths))[:max(counts)];save(args.output_dir/'selection.json',dict(method='deterministic largest-gap midpoint order; prefix batches span the entire sequence',indices=order,counts=counts))
    milestones=[]
    with (args.output_dir/'frames.jsonl').open('x') as journal:
        for number,index in enumerate(order,1):
            began=time.monotonic();data=read_original(paths[index])
            if hashlib.sha256(data).hexdigest()!=surveyed['files'][index]['sha256']:raise ValueError('Original bytes changed after inventory')
            record=integration.add(f'frame-{index:04d}',data)
            if record['state']=='accepted':
                with fits.open(BytesIO(data),memmap=False) as hdus:
                    for i,point in enumerate(trace_points):
                        contribution=trace_contribution(hdus[0].data,point,record['registration'],authority.pattern)
                        if contribution is not None:trace_sums[i]+=np.array(contribution)*record['weight'];trace_counts[i]+=record['weight']
            entry=dict(number=number,index=index,elapsed_seconds=time.monotonic()-began,record=record)
            journal.write(json.dumps(entry,allow_nan=False)+'\n');journal.flush()
            print(f"Frame {number}/{max(counts)} index={index}: {record['state']} {record.get('reason','')} ({entry['elapsed_seconds']:.2f}s)",flush=True)
            if number in counts:
                data,report=integration.product(redact_identifiers=True)
                if data is None:raise ValueError('Batch produced no valid scientific product')
                output=args.output_dir/f'stack-{number:04d}.fits';save(output,data)
                png,histogram=stacking.product_display(data,stretch='asinh');save(args.output_dir/f'stack-{number:04d}-common-asinh.png',png)
                display,display_info=stacking.product_display(data,stretch='background_asinh');save(args.output_dir/f'stack-{number:04d}-background-display.png',display)
                save(args.output_dir/f'stack-{number:04d}-display-settings.json',display_info)
                independent=cfitsio_check(output)
                # COVERAGE is unsigned FITS (BZERO=32768); Astropy cannot scale
                # that extension through a strict memory map.
                with fits.open(output,mode='readonly',memmap=False,checksum=True) as hdus:
                    checksum_ok=all(hdu.verify_checksum()==1 and hdu.verify_datasum()==1 for hdu in hdus)
                    trace_actual=np.array([hdus[0].data[:,y,x] for x,y in trace_points]);trace_expected=trace_sums/trace_counts[:,None]
                    trace_error=float(np.abs(trace_actual-trace_expected).max())
                    provenance=hdus['PROVENANCE'].data['JSON'][0]
                    provenance_ok=hashlib.sha256(provenance.encode('ascii')).hexdigest()==hdus[0].header['PROVHASH']
                    weights_equal_counts=bool(np.array_equal(hdus['COVERAGE'].data,hdus['WEIGHTS'].data))
                    private_absent=not any(key in hdus[0].header for key in ('SITELAT','SITELONG','TELESCOP','SENSORID','INSTRUME'))
                if not checksum_ok or trace_error>.002 or not provenance_ok or not weights_equal_counts or not private_absent:raise ValueError('Independent scientific checkpoint validation failed')
                check=dict(frames=number,accepted=report['accepted'],rejected=report['rejected'],actual_integration_seconds=report['actual_integration_seconds'],
                           elapsed_seconds=time.monotonic()-start,peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
                           cfitsio=independent,output_sha256=report['sha256'],histogram=histogram,all_hdu_checksums=checksum_ok,provenance_hash_valid=provenance_ok,
                           uniform_weights_equal_coverage=weights_equal_counts,protected_header_fields_absent=private_absent,
                           independent_photon_trace_maximum_error_adu=trace_error,trace_points_xy=trace_points,trace_expected_rgb=trace_expected.tolist(),trace_actual_rgb=trace_actual.tolist())
                save(args.output_dir/f'stack-{number:04d}-report.json',report);save(args.output_dir/f'stack-{number:04d}-checks.json',check);milestones.append(check)
                print('Scientific checkpoint',number,'accepted',report['accepted'],'rejected',report['rejected'],flush=True)
                del data,png
                if args.pause_after==number:
                    answer=input('Checkpoint ready for offline review. Type CONTINUE to process more saved frames: ')
                    if answer.strip()!='CONTINUE':raise ValueError('Qualification expansion stopped; completed scientific products retained')
    unchanged=all(digest(path)==item['sha256'] for path,item in zip(paths,surveyed['files']))
    if not unchanged or digest(args.reference)!=reference_hash:raise ValueError('Read-only original/reference integrity changed')
    save(args.output_dir/'summary.json',dict(schema_version=1,real_saved_observations=True,originals_unchanged=unchanged,reference_unchanged=True,
         hardware_requests=0,calibration_masters_applied=False,black_level_subtracted=False,milestones=milestones,elapsed_seconds=time.monotonic()-start))
    print('Qualification completed; all original/reference hashes unchanged',flush=True)


if __name__=='__main__':main()

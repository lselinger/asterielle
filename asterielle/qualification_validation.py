# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent saved-product measurements: local annular photometry/centroids.

No catalogue sky coordinates, site/device headers, calibration guesses or image
modification. Reference normalization is fitted for comparison, never applied to
the scientific product. This is an offline analysis consumer, not acquisition.
"""
import argparse
import json
from pathlib import Path
import time
from .cfa_qualification import StoredCfaQualification
from . import scientific as science,stacking
from .saved_fits_qualification import REGISTRATION,aperture,digest,save,read_original


def local_centroid(image,x,y):
    np,_=stacking.libraries();ix,iy=int(round(x)),int(round(y));radius=10
    if min(ix,iy)<radius or ix+radius>=image.shape[1] or iy+radius>=image.shape[0]:return None
    yy,xx=np.mgrid[iy-radius:iy+radius+1,ix-radius:ix+radius+1]
    distance=(xx-x)**2+(yy-y)**2;inside=distance<=4.5**2;ring=(distance>=7**2)&(distance<=10**2)
    data=image[iy-radius:iy+radius+1,ix-radius:ix+radius+1];sky=float(np.median(data[ring]));noise=max(.5,float(1.4826*np.median(np.abs(data[ring]-sky))))
    weights=np.maximum(data-sky,0)*inside
    if weights.max()<10*noise or weights.sum()<=0:return None
    return np.array([(weights*xx).sum(),(weights*yy).sum()])/weights.sum()


def validate_product(path,reference_path,first_original,*,qualification):
    np,fits=stacking.libraries()
    source=qualification.resolve(science.read_sensor(first_original))
    if digest(reference_path)!=qualification.reference_sha256:raise ValueError('Independent reference does not match the CFA evidence')
    with fits.open(path,mode='readonly',memmap=False) as hdus:
        image=np.array(hdus[0].data,dtype=np.float32,copy=True);coverage=hdus['COVERAGE'].data.copy();header=hdus[0].header
        pixsize=header.get('XPIXSZ');algorithm=header.get('REGMETH')
        provenance=json.loads(hdus['PROVENANCE'].data['JSON'][0])
        if provenance.get('cfa_qualification')!=qualification.summary():raise ValueError('Product CFA evidence differs from the qualified inputs')
    with fits.open(reference_path,mode='readonly',memmap=True) as hdus:
        scale=pixsize/hdus[0].header['XPIXSZ'];step=int(round(scale))
        if not 1<=step<=4 or abs(scale-step)>1e-4:raise ValueError('Unsupported independent comparison scale')
        if image.ndim!=3 or image.shape[0]!=3 or hdus[0].data.ndim!=3 or hdus[0].data.shape[0]!=3:raise ValueError('Explicit three-plane RGB products required')
        reference=np.array(hdus[0].data[:,::step,::step][:,::-1,:],dtype=np.float32,copy=True)
        if reference.max()<=1:reference*=65535
    gray=image.mean(axis=0);refgray=reference.mean(axis=0)
    quality=stacking.detect_stars(gray,encoding_ceiling=None,max_stars=120)
    ref_quality=stacking.detect_stars(refgray,encoding_ceiling=None,max_stars=120)
    transform=stacking.register(ref_quality,quality,reference.shape[-2:],**{k:v for k,v in REGISTRATION.items() if k!='catalogue_size'})
    matrix=np.array(transform['rotation']);shift=np.array(transform['translation']);flux=[];ref_flux=[]
    for star in quality['stars']:
        x,y=star['x'],star['y'];px,py=np.array([x,y]) @ matrix.T+shift
        if not 16<x<image.shape[2]-16 or not 16<y<image.shape[1]-16:continue
        if coverage[int(y)-10:int(y)+11,int(x)-10:int(x)+11].min()<coverage.max()*.9:continue
        if image[:,int(y)-8:int(y)+9,int(x)-8:int(x)+9].max()>=65535:continue
        a,b=aperture(image,x,y),aperture(reference,px,py)
        if a is not None and b is not None and min(a.min(),b.min())>0:flux.append(a);ref_flux.append(b)
    flux=np.array(flux);ref_flux=np.array(ref_flux)
    if len(flux)<20:raise ValueError('Too few measured stars for independent RGB comparison')
    difference=np.log(flux[:,[0,2]]/flux[:,[1]])-np.log(ref_flux[:,[0,2]]/ref_flux[:,[1]])
    offset=np.median(difference,axis=0);residual=difference-offset
    # Hash-scoped authority is checked again; no global stored-CFA assumption.
    raw_rgb,_,_,_=science.reconstruct(source.pixels,source.valid,source.cfa)
    raw_gray=raw_rgb.mean(axis=0)
    independent=stacking.detect_stars(raw_gray,encoding_ceiling=None,max_stars=240)['stars'][120:]
    shifts=[]
    for star in independent:
        x,y=star['x'],star['y'];ix,iy=int(round(x)),int(round(y))
        if not 16<ix<gray.shape[1]-16 or not 16<iy<gray.shape[0]-16:continue
        if coverage[iy-10:iy+11,ix-10:ix+11].min()<coverage.max()*.9:continue
        if source.pixels[iy-8:iy+9,ix-8:ix+9].max()>=65535:continue
        a,b=local_centroid(raw_gray,x,y),local_centroid(gray,x,y)
        if a is not None and b is not None:shifts.append(b-a)
    if len(shifts)<20:raise ValueError('Too few unused stars for independent centroid validation')
    shifts=np.array(shifts);centroids=dict(stars=len(shifts),method='Unused reference-catalogue stars; independent radius-4.5 positive moments and radius-7-to-10 annular background')
    if len(shifts):
        radial=np.sqrt((shifts**2).sum(axis=1));centroids.update(rms_pixels=float(np.sqrt((shifts**2).sum(axis=1).mean())),median_pixels=float(np.median(radial)),p95_pixels=float(np.percentile(radial,95)),maximum_pixels=float(radial.max()))
    def background(data):
        summaries=[]
        for plane in data:
            crop=plane[300:-300,300:-300];difference=np.diff(crop,axis=1)
            tiles=[float(np.median(tile)) for row in np.array_split(crop,6,axis=0) for tile in np.array_split(row,4,axis=1)]
            summaries.append(dict(median_adu=float(np.median(crop)),adjacent_difference_mad_adu=float(1.4826*np.median(np.abs(difference-np.median(difference)))),tile_median_span_adu=float(max(tiles)-min(tiles))))
        return summaries
    return dict(schema_version=1,product_registration_model=algorithm,
                siril_comparison=dict(reference_reflection='Y',reference_downsample_stride=step,transform=transform,stars=len(flux),
                    channel_flux_pearson=[float(np.corrcoef(flux[:,i],ref_flux[:,i])[0,1]) for i in range(3)],
                    comparison_only_channel_flux_scales=np.median(ref_flux/flux,axis=0).tolist(),
                    comparison_only_chromatic_log_offsets=offset.tolist(),chromatic_log_ratio_mad=(1.4826*np.median(np.abs(residual),axis=0)).tolist(),
                    equality_claim=False,absolute_colour_or_photometry_qualified=False),
                independent_native_star_centroids=centroids,background=dict(first_original=background(raw_rgb),integrated=background(image),
                    note='Adjacent differences are correlated after interpolation; tile span includes nebula and sky gradients, not a flat-field calibration metric'),
                saturation_limitations='Encoding-ceiling pixels excluded where observed; unknown physical ADC saturation and individual-frame clipping are not fully excluded')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',required=True,type=Path)
    parser.add_argument('--input-dir',required=True,type=Path)
    parser.add_argument('--reference',required=True,type=Path)
    parser.add_argument('--counts',default='20,100,376')
    parser.add_argument('--output-dir',type=Path)
    args=parser.parse_args(argv);counts=sorted(set(int(v) for v in args.counts.split(',')))
    if not counts or not 1<=min(counts)<=max(counts)<=4096:raise ValueError('Bounded validation counts required')
    root=args.run_dir;inventory=json.loads((root/'inventory.json').read_text())
    destination=args.output_dir or root
    if args.input_dir.resolve() in (destination.resolve(),*destination.resolve().parents):raise ValueError('Analysis outputs must be outside the originals')
    if args.output_dir:destination.mkdir(mode=0o700,parents=True,exist_ok=False)
    evidence=json.loads((root/'cfa-evidence.json').read_text())['qualification']
    authority=StoredCfaQualification(evidence['stored_pattern'],frozenset(v['sha256'] for v in inventory['files']),evidence['reference_sha256'],tuple(evidence['comparisons']))
    paths=sorted(p for p in args.input_dir.iterdir() if p.suffix.lower() in ('.fit','.fits','.fts'))
    if len(paths)!=inventory['count'] or not paths:raise ValueError('Original source inventory differs')
    original=read_original(paths[0])
    for count in counts:
        began=time.monotonic()
        result=validate_product(root/f'stack-{count:04d}.fits',args.reference,original,qualification=authority)
        result.update(validation_seconds=time.monotonic()-began,product_sha256=digest(root/f'stack-{count:04d}.fits'))
        save(destination/f'stack-{count:04d}-analysis.json',result)
        print(json.dumps(dict(frames=count,centroids=result['independent_native_star_centroids'],stellar_colour=result['siril_comparison']['channel_flux_pearson'])),flush=True)


if __name__=='__main__':main()

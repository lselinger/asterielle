# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded local capture history and exports. Never constructs a device transport."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import stat
import struct
from threading import Lock
from uuid import uuid4

from .config_paths import directory_fd
from .preview import Pixels, PIXEL, IMAGE_BYTES, MAX_PIXELS, MAX_SIDE, MAX_NATIVE_DISPLAY_BYTES, MAX_PNG_BYTES, display_png, display_description
from . import fits_export

ID=re.compile(r'[0-9a-f]{32}\Z')
HASH=re.compile(r'[0-9a-f]{64}\Z')
MAX_RECORDS=100
MAX_ENTRIES=4096
DETAIL_FIELDS={'source','model','requested_exposure_seconds','actual_exposure_seconds','gain',
               'captured_at','received_at','command_sent_at','bayer_pattern','bayer_offset_x','bayer_offset_y','bayer_source',
               'imaging_mode','sequence_id','sequence_index','sequence_count','target','filter_name',
               'offset','readout_mode','bin_x','bin_y','start_x','start_y','driver_version','survey','attribution'}

class CaptureError(ValueError):pass

def details(value):
    if type(value) is not dict or set(value)-DETAIL_FIELDS:raise CaptureError('Capture metadata has an unsupported schema')
    out=dict(value)
    if out.get('source','unknown') not in ('unknown','native_alpaca','synthetic_fixture'):raise CaptureError('Capture source is invalid')
    if 'attribution' in out and out['attribution'] != 'unverified':
        raise CaptureError('Unknown exposure attribution state')
    if out.get('filter_name') is not None:
        name=out['filter_name']
        if type(name) is not str or not 0<len(name)<=32 or not name.isascii() or not name.isprintable():
            raise CaptureError('Invalid filter readback.')
    if out.get('model') not in (None,'Seestar S30 Pro','Seestar S30','Seestar S50','Seestar S50 Pro'):raise CaptureError('Capture model is invalid')
    if out.get('driver_version') is not None and not fits_export.valid_camera_driver(out['driver_version']):raise CaptureError('Capture driver version is invalid')
    for key in ('requested_exposure_seconds','actual_exposure_seconds'):
        v=out.get(key)
        if v is not None and (type(v) not in (int,float) or not 0<v<=86400 or not math.isfinite(v)):raise CaptureError('Capture duration is invalid')
    gain=out.get('gain')
    if gain is not None and (type(gain) is not int or not 0<=gain<=2**31-1):raise CaptureError('Capture gain is invalid')
    for key in ('offset','readout_mode','bin_x','bin_y','start_x','start_y'):
        v=out.get(key)
        if v is not None and (type(v) is not int or not 0<=v<=65535 or key in ('bin_x','bin_y') and v<1):raise CaptureError('Capture sensor geometry/setting is invalid')
    for key in ('captured_at','received_at','command_sent_at'):
        v=out.get(key)
        if v is not None:
            try:
                if type(v) is not str or len(v)>40:raise ValueError()
                fits_export.timestamp(v)
            except (ValueError,TypeError,AttributeError):raise CaptureError('Capture timestamp is invalid') from None
    if out.get('bayer_source') not in (None,'alpaca_sensor_type_and_offsets'):raise CaptureError('Unknown Bayer evidence source')
    if out.get('bayer_pattern') not in (None,'RGGB','BGGR','GRBG','GBRG'):raise CaptureError('Bayer pattern is invalid')
    for key in ('bayer_offset_x','bayer_offset_y'):
        if out.get(key) is not None and (type(out[key]) is not int or out[key] not in (0,1)):raise CaptureError('Bayer offset is invalid')
    if out.get('imaging_mode') not in (None,'deep_sky','terrestrial'):raise CaptureError('Imaging mode is invalid')
    sequence=[out.get(k) for k in ('sequence_id','sequence_index','sequence_count')]
    if any(v is not None for v in sequence):
        identifier,index,count=sequence
        if (type(identifier) is not str or not ID.fullmatch(identifier) or type(index) is not int
                or type(count) is not int or not 1<=index<=count<=20):raise CaptureError('Sequence metadata is invalid')
    target=out.get('target')
    if target is not None:
        if (type(target) is not dict or set(target)!={'id','name','frame','ra_hours','dec_degrees'}
                or any(type(target[k]) is not str or not 0<len(target[k])<=100 or not target[k].isprintable() for k in ('id','name'))
                or target['frame']!='J2000' or type(target['ra_hours']) not in (int,float) or not 0<=target['ra_hours']<24 or not math.isfinite(target['ra_hours'])
                or type(target['dec_degrees']) not in (int,float) or not -90<=target['dec_degrees']<=90 or not math.isfinite(target['dec_degrees'])
                or out.get('imaging_mode')=='terrestrial'):raise CaptureError('Capture target is invalid')
    if 'survey' in out:
        from .assisted_survey import validate_survey_capture
        if out.get('source') != 'native_alpaca' or out.get('imaging_mode') != 'terrestrial':
            raise CaptureError('Survey pose requires a physical terrestrial exposure.')
        try:
            validate_survey_capture(out['survey'])
        except ValueError as error:
            raise CaptureError(str(error)) from error
    return out

def regular(fd,name,limit):
    raw=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    try:
        info=os.fstat(raw)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or not 0<info.st_size<=limit:raise CaptureError('Capture file is not a bounded regular file')
        return os.fdopen(raw,'rb'),info
    except BaseException:os.close(raw);raise

def read_json(fd,name):
    stream,_=regular(fd,name,16384)
    try:return json.load(stream)
    except (ValueError,UnicodeError):raise CaptureError('Capture metadata is damaged') from None
    finally:stream.close()

class CaptureStore:
    def __init__(self,directory):self.directory=directory;self.work=Lock()

    @contextmanager
    def root(self):
        from .storage import area_fd
        child=area_fd(self.directory,'captures')
        try:yield child
        finally:os.close(child)

    @contextmanager
    def operation(self):
        if not self.work.acquire(blocking=False):raise CaptureError('Another local image is being prepared; try again shortly')
        try:yield
        finally:self.work.release()

    def metadata(self,fd,identifier):
        if type(identifier) is not str or not ID.fullmatch(identifier):raise CaptureError('Invalid capture reference')
        value=read_json(fd,identifier+'.json')
        if type(value) is not dict:raise CaptureError('Capture metadata is damaged')
        width,height,element=value.get('width'),value.get('height'),value.get('element')
        allowed={p.format:p for p in PIXEL.values()}
        if (type(width) is not int or type(height) is not int or not 0<width<=MAX_SIDE or not 0<height<=MAX_SIDE
                or width*height>MAX_PIXELS or type(element) is not str or element not in allowed
                or value.get('order')!='X-major (Alpaca)' or type(value.get('camera')) is not int or value['camera'] not in (0,1)
                or type(value.get('sha256')) is not str or not HASH.fullmatch(value['sha256'])):raise CaptureError('Capture geometry or format is invalid')
        channels=value.get('channels',1)
        if type(channels) is not int or channels not in (1,3):raise CaptureError('Invalid colour plane count')
        size=width*height*allowed[element].size*channels
        if type(value.get('bytes')) is not int or value['bytes']!=size or size>IMAGE_BYTES:raise CaptureError('Capture size is invalid')
        meta={};warning=None
        if 'capture' in value:
            try:meta=details(value['capture'])
            except CaptureError:warning='Optional capture metadata is invalid; source and missing values are not inferred'
        try:
            extra=read_json(fd,identifier+'.capture.json')
            if type(extra) is not dict or type(extra.get('schema_version')) is not int or extra['schema_version']!=1 or extra.get('source_sha256')!=value['sha256']:
                raise CaptureError('Capture metadata does not match this raster')
            meta=details({k:v for k,v in extra.items() if k not in ('schema_version','source_sha256')})
        except FileNotFoundError:pass
        except (CaptureError,OSError):meta={};warning='Enriched metadata is damaged or mismatched; original data is preserved'
        if meta.get('attribution') == 'unverified':
            warning = 'Raster retained. Exposure identity and equipment readiness were unverified.'
        meta=dict(meta,camera=value['camera'])
        saved=os.stat(identifier+'.json',dir_fd=fd,follow_symlinks=False).st_mtime
        return value,meta,warning,datetime.fromtimestamp(saved,timezone.utc).isoformat()

    def list(self, *, survey_run=None):
        items=[];truncated=False;free=None
        try:
            with self.root() as fd:
                try:
                    usage=os.fstatvfs(fd);free=usage.f_bavail*usage.f_frsize
                except OSError:pass
                candidates=set()
                with os.scandir(fd) as entries:
                    for count,entry in enumerate(entries):
                        if count>=MAX_ENTRIES:truncated=True;break
                        for extension in ('.json','.pixels'):
                            if entry.name.endswith(extension) and ID.fullmatch(entry.name[:-len(extension)]):candidates.add(entry.name[:-len(extension)])
                for identifier in candidates:
                    try:
                        raw,meta,warning,saved=self.metadata(fd,identifier)
                        if survey_run is not None and (raw['camera']!=1 or meta.get('survey',{}).get('run_id')!=survey_run):
                            continue
                        stream,info=regular(fd,identifier+'.pixels',IMAGE_BYTES);stream.close()
                        if info.st_size!=raw['bytes']:raise CaptureError('Original raster is incomplete')
                        item=dict(id=identifier,state='available',camera=raw['camera'],camera_name='Telephoto camera' if raw['camera']==0 else 'Wide-angle camera',
                                  width=raw['width'],height=raw['height'],element=raw['element'],**({'channels':3} if raw.get('channels',1)==3 else {}),display_transform=display_description(meta=meta,channels=raw.get('channels',1)),source=meta.get('source','unknown'),
                                  original_bytes=raw['bytes'],
                                  captured_at=meta.get('captured_at'),received_at=meta.get('received_at'),saved_at=saved,
                                  requested_exposure_seconds=meta.get('requested_exposure_seconds'),actual_exposure_seconds=meta.get('actual_exposure_seconds'),
                                  gain=meta.get('gain'),model=meta.get('model'),bayer_pattern=meta.get('bayer_pattern'),
                                  imaging_mode=meta.get('imaging_mode'),sequence_id=meta.get('sequence_id'),sequence_index=meta.get('sequence_index'),sequence_count=meta.get('sequence_count'),target=meta.get('target'),
                                  original_available=True,preview_available=True,fits_available=raw['element']=='<H',
                                  integrity='Checked when opened or exported',metadata_warning=warning)
                        if raw['camera'] == 1 and meta.get('survey'):
                            item['survey'] = meta['survey']
                        from .capture_observations import read as observation
                        try:item['observation']=observation(fd,identifier,raw,meta)
                        except (CaptureError,OSError,ValueError,TypeError):
                            item['observation']=None;item['observation_warning']='Image observation could not be verified; original capture is unchanged.'
                    except (CaptureError,OSError,ValueError):
                        if survey_run is not None:continue
                        item=dict(id=identifier,state='unavailable',reason='Capture is incomplete, damaged or unsafe; files preserved',original_available=False,preview_available=False,fits_available=False)
                    items.append(item)
                items.sort(key=lambda i:(i.get('received_at') or i.get('saved_at') or '',i['id']),reverse=True)
                truncated=truncated or len(items)>MAX_RECORDS;items=items[:MAX_RECORDS]
        except FileNotFoundError:pass
        except OSError:raise CaptureError('Local capture folder is unavailable or unsafe') from None
        return dict(schema_version=1,observation_associations_supported=True,captures=items,truncated=truncated,storage=dict(local_copy=True,free_bytes=free,source='computer_filesystem',telescope='unqualified',computer_only='unqualified',both='unqualified',
                    description='Local copies work. Telescope saving and suppression of telescope copies are unverified. Downloads use your browser destination.'))

    def image(self,fd,identifier):
        raw,meta,_,_=self.metadata(fd,identifier)
        stream,info=regular(fd,identifier+'.pixels',IMAGE_BYTES)
        with stream:data=stream.read(IMAGE_BYTES+1)
        if len(data)!=raw['bytes'] or hashlib.sha256(data).hexdigest()!=raw['sha256']:raise CaptureError('Original pixel integrity check failed; files preserved')
        return Pixels(raw['width'],raw['height'],memoryview(data),struct.Struct(raw['element']),raw.get('channels',1)),meta

    def preview(self, identifier, *, native=False, survey_structure=False):
        with self.operation(),self.root() as fd:
            image,meta=self.image(fd,identifier)
            if survey_structure:
                if not meta.get('survey'):raise CaptureError('This capture has no survey presentation.')
                from .survey_display import environmental_png
                return environmental_png(image)
            png = display_png(image, lambda: None, colour=meta, native=native)
            if len(png) > (MAX_NATIVE_DISPLAY_BYTES if native else MAX_PNG_BYTES):
                raise CaptureError('Local preview exceeds its size limit')
            return png

    def fits(self,identifier):
        """Return an already validated temporary file; caller must close it."""
        with self.operation(),self.root() as fd:
            image,meta=self.image(fd,identifier)
            if image.element.format!='<H':raise CaptureError('FITS export currently supports unsigned-16 sensor data only')
            name='.fits-export-'+uuid4().hex
            raw=os.open(name,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            os.unlink(name,dir_fd=fd) # Anonymous temporary output; never overwrites capture data.
            out=os.fdopen(raw,'w+b')
            try:fits_export.write(out,image,meta);out.seek(0);return out
            except BaseException:out.close();raise

    def original(self,identifier):
        with self.operation(),self.root() as fd:
            self.image(fd,identifier) # Integrity check before exposing bytes.
            stream,info=regular(fd,identifier+'.pixels',IMAGE_BYTES)
            # Keep the verified inode pinned; reject an in-place change since verification.
            try:
                data=stream.read(IMAGE_BYTES+1);raw,_,_,_=self.metadata(fd,identifier)
                if len(data)!=raw['bytes'] or hashlib.sha256(data).hexdigest()!=raw['sha256']:raise CaptureError('Original pixel integrity check failed')
                stream.seek(0);return stream
            except BaseException:stream.close();raise

    def export_metadata(self,identifier):
        with self.root() as fd:
            raw,meta,warning,_=self.metadata(fd,identifier)
            result={k:raw[k] for k in ('width','height','element','order','camera','sha256','bytes')}
            if raw.get('channels',1)==3:result['channels']=3
            result.update(format='Alpaca unmodified integer raster',capture={k:v for k,v in meta.items() if k!='camera'})
            if warning:result['metadata_warning']=warning
            return result

    def analysis(self,identifier):
        """Statistics of verified original scalar samples, never stretched PNGs."""
        with self.operation(),self.root() as fd:
            image,_=self.image(fd,identifier)
            if image.element.format!='<H' or image.channels!=1:raise CaptureError('Raw histogram currently supports scalar unsigned-16 rasters only')
            from .acquisition import statistics
            stats=statistics(image,lambda:None)
            bins=[0]*64;zeros=ceiling=0
            for (value,) in struct.iter_unpack('<H',image.data):
                bins[value//1024]+=1
                zeros+=value==0;ceiling+=value==65535
            return dict(schema_version=1,id=identifier,source='verified_original_pixels',
                statistics=stats,histogram=dict(counts=bins,bin_width=1024,minimum=0,maximum=65535),
                zero_value_pixels=zeros,encoding_ceiling_pixels=ceiling,
                note='All original scalar samples; CFA positions are combined when present. Encoding-bound counts do not establish physical sensor saturation. No debayering, colour or calibrated flux is inferred.')

    def annotate(self,identifier,values,source_sha256):
        """Internal offline migration only: hash-bind known facts, never guess them."""
        values=details(values)
        with self.operation(),self.root() as fd:
            self.image(fd,identifier);raw,_,_,_=self.metadata(fd,identifier)
            if source_sha256!=raw['sha256']:raise CaptureError('Evidence does not match this capture')
            data=dict(values,schema_version=1,source_sha256=source_sha256)
            name=identifier+'.capture.json'
            try:
                old=read_json(fd,name)
                if old!=data:raise CaptureError('Existing capture annotation preserved; explicit review required')
                return
            except FileNotFoundError:pass
            out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            with os.fdopen(out,'w') as stream:json.dump(data,stream,allow_nan=False);stream.flush();os.fsync(stream.fileno())

    def save_fits(self,identifier):
        """Explicit local export for offline tooling; the HTTP download uses fits()."""
        source=self.fits(identifier)
        try:
            with self.root() as fd:
                name=identifier+'.fits'
                out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
                with os.fdopen(out,'wb') as stream:
                    for block in iter(lambda:source.read(65536),b''):stream.write(block)
                    stream.flush();os.fsync(stream.fileno())
                return name
        finally:source.close()

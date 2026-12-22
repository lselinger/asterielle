# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Small standards-compliant unsigned-16 primary-image writer. No image processing."""
from datetime import datetime, timezone
import struct

from .preview import Pixels, MAX_PIXELS, MAX_SIDE, IMAGE_BYTES

BLOCK=2880

def card(key,value=None,comment=None):
    if key in ('END','HISTORY'):
        text=key.ljust(8)+(str(value) if value is not None else '')
    else:
        if type(value) is bool:encoded='T' if value else 'F'
        elif type(value) in (int,float):encoded=str(value)
        elif type(value) is str:encoded="'"+value.replace("'","''")+"'"
        else:raise ValueError('Unsupported FITS card value')
        text=key.ljust(8)+'= '+(encoded.ljust(20) if type(value) is str else encoded.rjust(20))
        if comment:text+=' / '+comment
    if len(text)>80 or not text.isascii() or any(ord(c)<32 for c in text):
        raise ValueError('Invalid FITS header card')
    return text.ljust(80).encode('ascii')

def timestamp(value, *, timespec="microseconds"):
    stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
    if stamp.tzinfo is None:raise ValueError('Timestamp needs explicit UTC offset')
    return stamp.astimezone(timezone.utc).isoformat(timespec=timespec).replace('+00:00','')

def valid_camera_driver(value):
    # Even with FITS quote escaping, a 32-character value fits one card.
    return type(value) is str and len(value) <= 32 and bool(value.strip()) and value.isascii() and value.isprintable()

def header(image,meta):
    cards=[card('SIMPLE',True),card('BITPIX',16),card('NAXIS',3 if image.channels==3 else 2),card('NAXIS1',image.width),
           card('NAXIS2',image.height),card('BSCALE',1),card('BZERO',32768),card('EXTEND',True),
           card('ORIGIN','OpenSeestar'),card('ORIGSRC',{'native_alpaca':'ALPACA','synthetic_fixture':'SYNTHETIC','archived_rehearsal':'ARCHIVED'}.get(meta.get('source'),'UNKNOWN'))]
    if meta.get('source') == 'synthetic_fixture':
        if meta.get('captured_at'):
            cards.append(card('TIMESRC', 'SIMULATED'))
        if meta.get('requested_exposure_seconds') is not None and meta.get('actual_exposure_seconds') is None:
            cards.append(card('EXPSRC', 'SIMULATED'))
            cards.append(card('EXPTIME', meta['requested_exposure_seconds'], 'Simulated exposure seconds'))
    if image.channels==3:
        cards.insert(5,card('NAXIS3',3));cards.extend([card('CTYPE3','RGB'),card('CORDER','RGB')])
    number=meta.get('camera')
    if valid_camera_driver(meta.get('driver_version')):cards.append(card('CAMDRVR',meta['driver_version']))
    if type(number) is int and number in (0,1):cards.append(card('CAMNUM',number))
    if meta.get('filter_name'):cards.append(card('FILTER',meta['filter_name']))
    if meta.get('imaging_mode') in ('deep_sky','terrestrial'):cards.append(card('OBSMODE',meta['imaging_mode']))
    if meta.get('sequence_id'):
        cards.extend([card('SEQID',meta['sequence_id']),card('SEQINDEX',meta['sequence_index']),card('SEQCOUNT',meta['sequence_count'])])
    model=meta.get('model')
    if model in ('Seestar S30 Pro','Seestar S30','Seestar S50','Seestar S50 Pro'):
        cards.append(card('INSTRUME',model+(f' Camera {number}' if number in (0,1) else '')))
    for field,key,comment in [('actual_exposure_seconds','EXPTIME','Driver-reported exposure seconds'),
                               ('requested_exposure_seconds','REQEXPT','Requested seconds; not measured duration'),
                               ('gain','GAIN','Driver gain setting; not electrons/ADU')]:
        if meta.get(field) is not None:cards.append(card(key,meta[field],comment))
    for field,key in (('offset','OFFSET'),('readout_mode','READMODE'),('bin_x','XBINNING'),('bin_y','YBINNING'),('start_x','XORGSUBF'),('start_y','YORGSUBF')):
        if meta.get(field) is not None:cards.append(card(key,meta[field]))
    if meta.get('bin_x') is not None:cards.extend([card('BUNIT','ADU'),card('CFAORIG','STORED','Original Alpaca XY; no axis flip')])
    for field,key in [('captured_at','DATE-OBS'),('received_at','DATE-REC'),('command_sent_at','CMDSTART')]:
        if value := meta.get(field):
            # Retain the distinction between whole-second and fractional device
            # starts. Host command and receipt times retain their full precision.
            timespec = 'seconds' if field == 'captured_at' and '.' not in value else 'microseconds'
            cards.append(card(key, timestamp(value, timespec=timespec)))
    if any(meta.get(k) for k in ('captured_at','received_at','command_sent_at')):cards.append(card('TIMESYS','UTC'))
    if image.channels==1 and meta.get('bayer_pattern') in ('RGGB','BGGR','GRBG','GBRG'):
        cards.append(card('BAYERPAT',meta['bayer_pattern'],'Driver pattern; no debayering applied'))
        for field,key in [('bayer_offset_x','XBAYROFF'),('bayer_offset_y','YBAYROFF')]:
            if type(meta.get(field)) is int:cards.append(card(key,meta[field]))
    cards.extend([card('HISTORY','OpenSeestar export from unmodified integer raster; not native FITS.'),
                  card('HISTORY','X/Y samples preserved; no stretch, debayer, denoise or axis flip.'),card('END')])
    data=b''.join(cards)
    return data+b' '*((-len(data))%BLOCK)

def chunks(image,meta):
    if (type(image) is not Pixels or image.element.format!='<H' or type(image.width) is not int
            or type(image.height) is not int or not 0<image.width<=MAX_SIDE or not 0<image.height<=MAX_SIDE
            or image.width*image.height>MAX_PIXELS or image.channels not in (1,3) or len(image.data)!=image.width*image.height*2*image.channels
            or len(image.data)>IMAGE_BYTES):raise ValueError('FITS export supports bounded unsigned-16 rasters only')
    yield header(image,meta)
    # Alpaca [X,Y] has Y contiguous; FITS NAXIS1=X must be contiguous.
    # Convert representation, never stretch/clip pixel values or flip axes.
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is None:
        row=struct.Struct('>'+str(image.width)+'h')
        for plane in range(image.channels):
            for y in range(image.height):
                yield row.pack(*(image.element.unpack_from(image.data,2*((x*image.height+y)*image.channels+plane))[0]-32768 for x in range(image.width)))
    else:
        raster = np.frombuffer(image.data, dtype='<u2').reshape(image.width, image.height, image.channels)
        for plane in range(image.channels):
            for y in range(0, image.height, 32):
                rows = raster[:, y:y+32, plane].T
                # BZERO=32768 represents unsigned samples using the opposite sign bit.
                yield np.bitwise_xor(rows, np.uint16(32768)).astype('>u2').tobytes()
    yield b'\0'*((-(image.width*image.height*2*image.channels))%BLOCK)

def write(stream,image,meta):
    for data in chunks(image,meta):stream.write(data)

# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded environmental previews and raw survey exposure readbacks."""

import numpy as np

from .scientific_display import png_rgba


def data_view(image):
    return np.frombuffer(image.data,dtype=image.element.format).reshape(
        image.width,image.height,image.channels).transpose(1,0,2)


def exposure_quality(image):
    if image.element.format != '<H':
        return None
    values = data_view(image)[::11,::11]
    p02,p50,p998 = np.percentile(values,(2,50,99.8))
    return dict(p02=float(p02),p50=float(p50),p998=float(p998),
                full_scale_fraction=float(np.count_nonzero(values==65535)/values.size))


def environmental_png(image):
    import cv2

    native = data_view(image)
    # Area averaging aggregates CFA samples without a colour or white-balance
    # assumption. The view is only for locating environmental boundaries.
    scale = min(1., 640/max(image.width,image.height))
    sample = cv2.resize(native,(max(1,round(image.width*scale)),max(1,round(image.height*scale))),
                        interpolation=cv2.INTER_AREA)
    if sample.ndim==3:
        sample=sample.mean(axis=2)
    low,high=np.percentile(sample,(2,99.8))
    display = np.clip((sample.astype(np.float32)-low)/max(16,high-low),0,1)
    rgb = np.broadcast_to(display,(3,*display.shape))
    return png_rgba(rgb,np.ones(display.shape,dtype=bool),dict(
        representation='survey structure · area-averaged scalar samples',
        normalization=dict(method='common percentile interval',low=float(low),high=float(high)),original_modified=False))

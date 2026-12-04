# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic Gaussian-star camera fixture; never an astronomical observation."""
import math


def raster(index, camera=0, *, shape=None, angle=None, shift=None, noise=10, blur=1.25):
    from .stacking import libraries
    np, _ = libraries()
    if shape is None: shape = ((96,128),(90,160))[camera]
    height,width = shape
    rng = np.random.default_rng(4217)
    stars = []
    for y in np.linspace(15,height-16,3):
        for x in np.linspace(16,width-17,4):
            stars.append((x+rng.uniform(-3,3), y+rng.uniform(-3,3),rng.uniform(1200,4500)))
    theta = math.radians(angle if angle is not None else ((index-1)%7)*.3)
    rotation = np.array([[math.cos(theta),-math.sin(theta)],[math.sin(theta),math.cos(theta)]])
    offset = np.array(shift if shift is not None else [((index-1)%5)*.7, -((index-1)%4)*.6])
    yy,xx = np.mgrid[:height,:width]
    image = np.full(shape,900.,dtype=np.float64)
    for x,y,amplitude in stars:
        px,py = np.array([x,y]) @ rotation.T+offset
        image += amplitude*np.exp(-((xx-px)**2+(yy-py)**2)/(2*blur**2))
    image += np.random.default_rng(7612+index+camera*1000).normal(0,noise,size=shape)
    return np.rint(np.clip(image,0,65535)).astype(np.uint16)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local optical geometry. Requires a calibrated lens and explicit mount pose."""
from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, radians, sin

import numpy as np


@dataclass(frozen=True)
class Lens:
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    # Brown-Conrady radial (k1, k2, k3) and tangential (p1, p2).
    radial: tuple[float, float, float]
    tangential: tuple[float, float]
    radius: float                 # Fitted normalized domain. Do not extrapolate.

    def __post_init__(self):
        if (type(self.width) is not int or type(self.height) is not int
                or not 1 <= self.width <= 8192 or not 1 <= self.height <= 8192
                or len(self.radial) != 3 or len(self.tangential) != 2
                or not all(np.isfinite((self.fx, self.fy, self.cx, self.cy, self.radius, *self.radial, *self.tangential)))
                or min(self.fx, self.fy, self.radius) <= 0 or self.radius > 3
                or not 0 <= self.cx < self.width or not 0 <= self.cy < self.height):
            raise ValueError('Invalid lens parameters.')

    def _distortion(self, x, y):
        k1,k2,k3 = self.radial
        p1,p2 = self.tangential
        r2 = x*x+y*y
        scale = 1 + r2*(k1+r2*(k2+r2*k3))
        gradient = k1 + r2*(2*k2+3*k3*r2)
        xx = x*scale+2*p1*x*y+p2*(r2+2*x*x)
        yy = y*scale+p1*(r2+2*y*y)+2*p2*x*y
        mixed = 2*x*y*gradient+2*p1*x+2*p2*y
        jacobian = np.array(((scale+2*x*x*gradient+2*p1*y+6*p2*x, mixed),
                             (mixed, scale+2*y*y*gradient+6*p1*y+2*p2*x)))
        return np.array((xx, yy)), jacobian

    def _inside(self, pixel):
        u,v = pixel
        return np.isfinite(u) and np.isfinite(v) and 0 <= u < self.width and 0 <= v < self.height

    def ray(self, pixel):
        if not self._inside(pixel):
            raise ValueError('Pixel is outside the calibrated raster.')
        u,v = pixel
        desired = np.array(((u-self.cx)/self.fx, (v-self.cy)/self.fy))
        guess = desired.copy()
        for _ in range(24):
            prediction, jacobian = self._distortion(*guess)
            if np.linalg.det(jacobian) <= 1e-9:
                break
            error = prediction-desired
            if np.linalg.norm(error, ord=np.inf) < 1e-10:
                if np.linalg.norm(guess) > self.radius:
                    break
                ray = np.array((*guess, 1.))
                return ray/np.linalg.norm(ray)
            guess -= np.linalg.solve(jacobian, error)
            if not np.all(np.isfinite(guess)) or np.linalg.norm(guess) > self.radius*2 + .01:
                break
        raise ValueError('Pixel is outside the valid inverse distortion model.')

    def pixel(self, ray):
        x,y,z = vector(ray)
        if z <= 0 or hypot(x/z,y/z) > self.radius:
            raise ValueError('Direction is outside the calibrated lens domain.')
        xy,jacobian = self._distortion(x/z,y/z)
        pixel = (xy[0]*self.fx+self.cx, xy[1]*self.fy+self.cy)
        if np.linalg.det(jacobian) <= 1e-9 or not self._inside(pixel):
            raise ValueError('Direction is outside the calibrated raster.')
        return tuple(float(value) for value in pixel)


def vector(values):
    result = np.asarray(values, dtype=float)
    if result.shape != (3,) or not np.all(np.isfinite(result)) or not np.any(result):
        raise ValueError('Expected one finite nonzero ray.')
    return result


def rotation(matrix):
    matrix = np.asarray(matrix, dtype=float)
    if (matrix.shape != (3,3) or not np.all(np.isfinite(matrix))
            or not np.allclose(matrix.T@matrix, np.eye(3), atol=1e-8, rtol=0)
            or not np.isclose(np.linalg.det(matrix), 1., atol=1e-8, rtol=0)):
        raise ValueError('Camera boresight must be a proper rotation.')
    return matrix


def platform_to_enu(azimuth, elevation, roll):
    """Camera convention: right, raster down, forward. Output east, north, up."""
    if not all(np.isfinite((azimuth, elevation, roll))) or not -90 <= elevation <= 90:
        raise ValueError('Invalid horizontal mount pose.')
    a,e,r = map(radians, (azimuth, elevation, roll))
    right = np.array((cos(a),-sin(a),0.))
    down = np.array((sin(a)*sin(e),cos(a)*sin(e),-cos(e)))
    forward = np.array((sin(a)*cos(e),cos(a)*cos(e),sin(e)))
    return np.column_stack((right*cos(r)+down*sin(r), down*cos(r)-right*sin(r), forward))


def local_direction(enu):
    east,north,up = vector(enu)
    horizontal = hypot(east, north)
    azimuth = None if horizontal <= 1e-10*np.linalg.norm(enu) else degrees(atan2(east,north)) % 360
    return azimuth, degrees(atan2(up,horizontal))


def pixel_to_local(lens, pixel, pose, camera_to_platform):
    return local_direction(platform_to_enu(*pose)@rotation(camera_to_platform)@lens.ray(pixel))


def local_to_pixel(lens, azimuth, elevation, pose, camera_to_platform):
    forward = platform_to_enu(azimuth,elevation,0.)[:,2]
    return lens.pixel(rotation(camera_to_platform).T@platform_to_enu(*pose).T@forward)


def align_rays(camera_rays, platform_rays):
    """Fit a fixed boresight rotation to corresponding calibrated unit rays."""
    a,b = (np.array([vector(row)/np.linalg.norm(row) for row in rows])
           for rows in (camera_rays, platform_rays))
    if a.shape != b.shape or len(a) < 3 or any(np.linalg.matrix_rank(rays, tol=1e-4) < 3 for rays in (a,b)):
        raise ValueError('Alignment needs at least three spatially spread ray pairs.')
    u,_,vt = np.linalg.svd(b.T@a)
    fix = np.diag((1,1,np.linalg.det(u@vt)))
    fitted = rotation(u@fix@vt)
    return fitted

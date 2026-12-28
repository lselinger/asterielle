# SPDX-License-Identifier: GPL-3.0-or-later
"""Stop an owned mount and verify its physical state independently of the reply."""
from dataclasses import dataclass
from math import isfinite
from time import monotonic, sleep
from urllib.parse import urlencode

from .alpaca import S30_ALPACA_DRIVERS
from .alpaca_connection import BASE, command_ack
from .first_light import DRIVER, INTERFACE
from .survey import difference, stamp

# The newer driver admission applies to manual Alt/Az only.
UPDATED_MANUAL_DRIVER = '1.3.4'
S30_AUX_INTERFACES = (('camera', 0), ('camera', 1), ('focuser', 0), ('focuser', 1),
                      ('filterwheel', 0), ('switch', 0))
# Bound the gap between the last in-queue pose read and motion transmission.
STATIONARY_DISPATCH_SECONDS = 1.0
STATIONARY_FLAGS = ('tracking', 'slewing', 'athome', 'atpark', 'alignmentmode')


@dataclass(frozen=True)
class DispatchPose:
    values: dict
    sampled_since: float
    sampled_until: float

    @classmethod
    def read(cls, getter):
        started = monotonic()
        values = {name: getter(name) for name in ('altitude', 'azimuth', *STATIONARY_FLAGS)}
        return cls(values, started, monotonic())

    @property
    def expires_at(self):
        return self.sampled_since + STATIONARY_DISPATCH_SECONDS


def same_encoder_pose(first, second, *, altitude_tolerance=.02, azimuth_tolerance=.02):
    return (abs(first['altitude'] - second['altitude']) <= altitude_tolerance
            and abs(difference(first['azimuth'], second['azimuth'])) <= azimuth_tolerance)


def same_stationary_pose(first, second):
    return (all(first[member] == second[member] for member in STATIONARY_FLAGS)
            and same_encoder_pose(first, second))


def stationary_span(*samples):
    """Keep total observed drift within tolerance on both axes, across north."""
    if not samples:
        return False
    first = samples[0]
    if any(any(sample.get(name) is None or sample[name] != first.get(name)
               for name in STATIONARY_FLAGS) for sample in samples):
        return False
    if any(type(sample.get(axis)) not in (int, float) or not isfinite(sample[axis])
           for sample in samples for axis in ('altitude', 'azimuth')):
        return False
    altitude = [sample['altitude'] for sample in samples]
    azimuth = [difference(sample['azimuth'], first['azimuth']) for sample in samples]
    return max(altitude)-min(altitude) <= .02 and max(azimuth)-min(azimuth) <= .02


def manual_mount_driver(driver, interface):
    return driver == DRIVER or (driver == UPDATED_MANUAL_DRIVER and interface == INTERFACE)


def s30_alpaca_v3(driver, interface):
    """Recognize the two observed S30 Pro Alpaca v3 implementations."""
    return interface == INTERFACE and driver in S30_ALPACA_DRIVERS


def review_idle_handoff(read, interfaces, *, owned, deadline):
    """Check physical activity separately from the Alpaca connection flags."""
    def sample():
        pose = {key: read('telescope', 0, key) for key in
                ('tracking', 'slewing', 'athome', 'atpark', 'altitude', 'azimuth', 'alignmentmode')}
        if pose['tracking'] or pose['slewing']:
            raise PermissionError(
                'The telescope is tracking or moving. Stop and release it in the controlling app before connecting.')
        home = pose['athome'] and -90 <= pose['altitude'] <= -89
        deployed = not pose['athome'] and 0 <= pose['altitude'] <= 90 and not pose['atpark']
        if not (home or deployed):
            raise PermissionError('Park and arm readings disagree. Verify the arm and stow with the controlling app.')
        for kind, number in interfaces:
            if read(kind, number, 'connected') is not ((kind, number) in owned):
                raise PermissionError('An equipment connection changed or is still open. Release its controller first.')
        return pose

    return stationary_pose(sample, deadline=deadline,
                           error='The telescope did not confirm a stationary position. Check the controlling app.',
                           stable=('tracking','slewing','athome','atpark','alignmentmode'), reject_change=True)


def verify_manual_driver(worker, *, verify_identity=False):
    driver = worker.get('telescope',0,'driverversion')
    if not manual_mount_driver(driver, None) and not manual_mount_driver(
            driver, worker.get('telescope',0,'interfaceversion')):
        raise PermissionError('Manual movement is unqualified for this telescope driver.')
    if verify_identity or driver != DRIVER:
        worker.identity(driver=driver)
    return driver


def stop_axes(endpoint, axes, *, factory, owned, rows, connection_context=None):
    """Use a dedicated command stream. No command here can initiate motion."""
    missing = False
    for transaction, axis in enumerate(axes, 1):
        if not owned():
            return False
        row = dict(method='PUT', path=BASE+'moveaxis', axis=axis, rate=0,
                   client_id=41022, transaction=transaction, at=stamp())
        rows.append(row)
        try:
            raw = factory()
            body = urlencode(dict(ClientID=41022, ClientTransactionID=transaction, Axis=axis, Rate=0))
            result = command_ack(connection_context, 'telescope', 0, lambda:
                raw._exchange(endpoint, 'PUT', BASE+'moveaxis', 1, body), transaction)
            row['error_number'] = result['ErrorNumber']
            acknowledged = raw.closed is True and result['ErrorNumber'] == 0
        except (OSError, RuntimeError, ValueError):
            acknowledged = False
        if not acknowledged:
            row['outcome'] = 'acknowledgement_unavailable'
            missing = True

    if missing and owned():
        transaction = 182
        row = dict(method='PUT', path=BASE+'abortslew', transaction=transaction, at=stamp())
        rows.append(row)
        try:
            raw = factory()
            result = command_ack(connection_context, 'telescope', 0, lambda:
                raw.pointing_command(endpoint, 'abortslew', {}, transaction, 1), transaction)
            row['error_number'] = result['ErrorNumber']
            acknowledged = raw.closed is True and result['ErrorNumber'] == 0
        except (OSError, RuntimeError, ValueError):
            acknowledged = False
        if not acknowledged:
            row['outcome'] = 'acknowledgement_unavailable'

    return not missing


class MountStopUnverified(RuntimeError):
    def __init__(self, message, *, missing_readback):
        super().__init__(message)
        self.missing_readback = missing_readback


def stationary_pose(read_pose, *, deadline, error, altitude_tolerance=.02, azimuth_tolerance=.02,
                    while_settling=None, stable=(), reject_change=False):
    """Require two consistent encoder readings and no Slewing flag."""
    previous = None
    missing_readback = False
    while monotonic() < deadline:
        try:
            pose = read_pose()
        except PermissionError:
            raise
        except OSError:
            # A failed read breaks the consecutive-observation requirement.
            previous = None
            missing_readback = True
        else:
            missing_readback = False
            if monotonic() >= deadline:
                break
            if previous is not None and any(previous[key] != pose[key] for key in stable):
                if reject_change:
                    raise PermissionError('Telescope Park, Home or alignment mode changed during handoff. Check Equipment and retry.')
                previous = None
            if pose['slewing']:
                previous = None
            elif previous is not None and same_encoder_pose(
                    previous, pose, altitude_tolerance=altitude_tolerance, azimuth_tolerance=azimuth_tolerance):
                return pose
            else:
                previous = pose
        next_sample = min(monotonic() + .35, deadline)
        if while_settling is not None and previous is not None:
            while_settling()
        sleep(max(0, next_sample - monotonic()))
    raise MountStopUnverified(error, missing_readback=missing_readback)

# SPDX-License-Identifier: GPL-3.0-or-later
"""Stop an owned mount and verify its physical state independently of the reply."""
from time import monotonic, sleep
from urllib.parse import urlencode

from .alpaca_connection import BASE, ack
from .survey import difference, stamp


def stop_axes(endpoint, axes, *, factory, owned, rows):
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
            result = ack(raw._exchange(endpoint, 'PUT', BASE+'moveaxis', 1, body), transaction)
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
            result = ack(raw.pointing_command(endpoint, 'abortslew', {}, transaction, 1), transaction)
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


def stationary_pose(read_pose, *, deadline, error, altitude_tolerance=.02, azimuth_tolerance=.02):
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
            if pose['slewing']:
                previous = None
            elif (previous is not None
                  and abs(pose['altitude'] - previous['altitude']) <= altitude_tolerance
                  and abs(difference(pose['azimuth'], previous['azimuth'])) <= azimuth_tolerance):
                return pose
            else:
                previous = pose
        sleep(min(.35, max(0, deadline - monotonic())))
    raise MountStopUnverified(error, missing_readback=missing_readback)

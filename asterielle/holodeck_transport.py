# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""An in-process Alpaca peer behind the actual HTTP and ImageBytes framing."""
import json
from datetime import datetime, timedelta
from time import sleep
from urllib.parse import parse_qs, urlencode, urlsplit

from .acquisition import recover_camera_read, recover_image_read
from .alpaca import AlpacaEndpoint, AlpacaError, HTTPTransport, _envelope
from .first_light import ImageTransport
from .preview import IMAGE_HEADER, PreviewError, alpaca_error

# A reserved fixture identity for the shared queue. The fixture never opens
# a kernel socket or accepts a user-supplied destination.
ENDPOINT = AlpacaEndpoint('127.0.0.1', 39983)
CLIENT = 48021


class MemorySocket:
    def __init__(self, peer):
        self.peer = peer
        self.timeout = 0.
        self.request = bytearray()
        self.response = b''
        self.position = 0
        self.fault = None

    def settimeout(self, seconds):
        self.timeout = seconds

    def connect(self, address):
        if address != (ENDPOINT.host, ENDPOINT.port):
            raise ConnectionError('Virtual transport refused a foreign destination.')

    def sendall(self, data):
        self.request.extend(data)

    def recv_into(self, destination, capacity):
        if not self.response:
            self.response, self.fault = self.peer.respond(bytes(self.request))
        if self.fault == 'delay':
            sleep(min(.13, self.timeout))
            self.fault = None
        if self.fault == 'timeout':
            sleep(self.timeout)
            raise TimeoutError('Virtual camera deadline expired.')
        if self.fault == 'reset':
            raise ConnectionResetError('Virtual connection closed before the response.')
        if self.fault == 'interrupt' and self.position >= 4096:
            raise ConnectionResetError('Virtual connection closed mid-image.')
        part = self.response[self.position:self.position+capacity]
        destination[:len(part)] = part
        self.position += len(part)
        return len(part)

    def close(self):
        self.response = b''


class VirtualHTTP(HTTPTransport):
    fixture_only = True

    def __init__(self, peer, *args, **options):
        super().__init__(*args, **options)
        self.peer = peer

    def _open_socket(self, family, endpoint):
        if endpoint != ENDPOINT:
            raise ConnectionError('Virtual transport refused a foreign destination.')
        return MemorySocket(self.peer)


class VirtualImage(VirtualHTTP, ImageTransport):
    pass


class CameraPeer:
    """Finite camera request surface with an exposure buffer and deterministic faults."""

    def __init__(self, rig):
        self.rig = rig
        self.sequence = self.transaction = 0
        self.scenario_revision = rig.scenario_revision
        self.buffer = None
        self.camera = 0
        self.stamp = None
        self.active = False
        self.starts = self.transfers = 0
        self.faults = []
        self.last_transport = None
        self.stale_attempts = 0

    def respond(self, request):
        headers, _, payload = request.partition(b'\r\n\r\n')
        method, url, _ = headers.split(b'\r\n', 1)[0].decode('ascii').split()
        route = urlsplit(url)
        params = parse_qs(route.query if method=='GET' else payload.decode('ascii'))
        transaction = int(params['ClientTransactionID'][0])
        member = route.path.rsplit('/',1)[-1]
        error, fault = 0, None
        value, media = None, 'application/json'
        if method == 'PUT' and member == 'startexposure':
            if not self.rig.connected:
                error = 1031
            elif self.rig.once('command'):
                error = 1035
                self.faults.append('exposure command rejected')
            else:
                self.starts += 1
                self.active = True
                self.buffer = None
                self.sequence += 1
                self.stamp = self.rig.now().isoformat()
        elif method == 'PUT' and member == 'abortexposure':
            self.active = False
        elif method == 'GET':
            if member == 'imagearray' and self.buffer is not None:
                if self.sequence == 2:
                    for scenario, effect in (('connection','reset'),('transfer','interrupt'),
                                              ('timeout','timeout'),('slow','delay'),('replacement','interrupt')):
                        if self.rig.once(scenario):
                            fault = effect
                            self.faults.append(effect)
                            if scenario=='replacement':
                                self.stamp = (datetime.fromisoformat(self.stamp)+timedelta(seconds=1)).isoformat()
                                self.faults.append('buffer replaced')
                            break
                pixels = self.buffer
                rank = 3 if pixels.channels == 3 else 2
                body = IMAGE_HEADER.pack(1,0,transaction,transaction,IMAGE_HEADER.size,
                                         8,8,rank,pixels.width,pixels.height,3 if rank==3 else 0)+pixels.data.tobytes()
                media = 'application/imagebytes'
                self.transfers += 1
            else:
                values = {'connected':self.rig.connected, 'imageready':self.buffer is not None,
                          'camerastate':2 if self.active else 0, 'lastexposurestarttime':self.stamp}
                if member in values:
                    value = values[member]
                    if self.sequence == 2 and member == 'camerastate':
                        if self.rig.once('telemetry'):
                            fault = 'reset'
                            self.faults.append('completion telemetry interrupted')
                        elif self.rig.scenario=='stale' and self.stale_attempts<2:
                            self.stale_attempts += 1
                            fault = 'reset'
                            self.faults.append('completion telemetry unavailable')
                else:
                    error = 1024
        else:
            error = 1024
        if media == 'application/json':
            body = json.dumps(dict(ClientTransactionID=transaction,ServerTransactionID=transaction,
                                   ErrorNumber=error,ErrorMessage='',Value=value)).encode()
        response = (f'HTTP/1.1 200 OK\r\nContent-Type: {media}\r\n'
                    f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode()
        return response+body, fault

    def command(self, method, member, **values):
        self.transaction += 1
        encoded = urlencode(dict(ClientID=CLIENT,ClientTransactionID=self.transaction,**values))
        path = f'/api/v1/camera/{self.camera}/{member}'
        transport = self.last_transport = VirtualHTTP(self)
        if method == 'GET':
            data = transport.get(ENDPOINT, path+'?'+encoded, .65)
        else:
            data = transport._exchange(ENDPOINT, method, path, .65, encoded)
        result = _envelope(data, self.transaction)
        if result['ErrorNumber']:
            if member=='startexposure':
                raise PreviewError('The virtual camera rejected the exposure command.',result['ErrorNumber'])
            raise alpaca_error(result['ErrorNumber'])
        return result['Value'], transport.closed

    def capture(self, camera, seconds, exposure, render, stop, notify):
        self.camera = camera
        if self.scenario_revision != self.rig.scenario_revision:
            self.scenario_revision = self.rig.scenario_revision
            self.sequence = self.stale_attempts = 0
        self.command('PUT', 'startexposure', Duration=seconds, Light='true')
        identity = self.stamp
        if stop.wait(exposure):
            self.command('PUT','abortexposure')
            return None
        try:
            self.buffer = render()
        finally:
            self.active = False
        if stop.is_set():
            return None
        if self.completion('camerastate', notify) != 0 or self.completion('imageready', notify) is not True:
            raise PreviewError('Virtual camera did not verify a completed exposure.')
        image = None

        def download():
            nonlocal image
            self.transaction += 1
            image = VirtualImage(self, ENDPOINT, camera, cancel=stop)
            return image.get_image(ENDPOINT, f'/api/v1/camera/{camera}/imagearray', .65,
                                   client_id=CLIENT, transaction=self.transaction)

        def same_buffer():
            return (not stop.is_set() and image.closed is True and
                    self.completion('connected', notify) is True and
                    self.completion('camerastate', notify) == 0 and
                    self.completion('imageready', notify) is True)

        try:
            return recover_image_read(download, expected_identity=identity,
                                      identity=lambda: self.completion('lastexposurestarttime', notify),
                                      ready=same_buffer, notify=notify)
        except (TimeoutError, ConnectionError, AlpacaError):
            if stop.is_set():
                return None
            raise

    def completion(self, member, notify):
        try:
            result = recover_camera_read(lambda: self.command('GET',member)[0],
                                         can_retry=lambda: self.last_transport.closed is True,
                                         notify=notify)
        except (TimeoutError, ConnectionError, AlpacaError):
            self.rig.camera_readback_available = False
            raise
        self.rig.camera_readback_available = True
        return result

    def receipt(self):
        return dict(starts=self.starts, transfers=self.transfers, injected_faults=list(self.faults))

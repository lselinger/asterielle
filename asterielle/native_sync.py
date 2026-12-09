# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only Seestar MyWorks discovery and verified preservation."""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest, sha256
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import select
import shutil
import stat
import subprocess
from threading import Event, RLock, Thread
from time import monotonic
from datetime import datetime, timezone

from .config_paths import directory_fd
from .storage import absolute, mount_identity, mounts

CHUNK = 1024 * 1024
MAX_PRODUCT = 192 * CHUNK
WORKS = ('MyWorks',)
FITS = ('.fit', '.fits', '.fts')
PHOTO = ('.jpg', '.jpeg')
STAMP = re.compile(r'(?P<target>.+)_(?P<stamp>\d{8}-\d{6})$')
STACK = re.compile(r'Stacked_(\d+)_(.+)', re.I)
SMB_ROW = re.compile(r'^  (.*?)\s+([A-Z]+)\s+(\d+)\s+((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+.+)$')
CONFIG = 'native-preservation.json'

SMB_CAPACITY = re.compile(r'^\s*(\d+) blocks of size (\d+)\. (\d+) blocks available\s*$')


def share_capacity(lines):
    for line in reversed(lines):
        match = SMB_CAPACITY.fullmatch(line)
        if match:
            blocks, size, available = map(int, match.groups())
            if 0 < blocks and 0 < size and 0 <= available <= blocks:
                return {'total_bytes': blocks * size, 'available_bytes': available * size}
    return None


def name_ok(name):
    return (0 < len(name) <= 200 and name not in ('.', '..')
            and all(c.isprintable() and c not in '/\\";*?[]' for c in name))


def identity(parts):
    return sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:24]


@contextmanager
def anchored(path, expected=None, *, require_mount=False, write=False):
    try:
        fd = directory_fd(path)
    except (OSError, ValueError) as error:
        raise OSError('Configured directory is unavailable. Check its path and mount.') from error
    try:
        active = mount_identity(fd)
        if expected is not None and tuple(expected) != active:
            raise OSError('Configured filesystem is unavailable or changed. Remount it or review Storage settings.')
        if require_mount and active[0] == '/':
            raise OSError('Mount the intended filesystem before saving this directory.')
        if write and not os.access('.', os.W_OK | os.X_OK, dir_fd=fd, effective_ids=True):
            raise PermissionError('The capture destination is not writable.')
        yield fd, active
    finally:
        os.close(fd)


@contextmanager
def folder(parent, name, *, create=False):
    if not name_ok(name):
        raise ValueError('Invalid product directory.')
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def file_at(parent, name, mode='rb'):
    flags = {'rb':os.O_RDONLY, 'ab':os.O_WRONLY | os.O_CREAT | os.O_APPEND,
             'xb':os.O_WRONLY | os.O_CREAT | os.O_EXCL}
    fd = os.open(name, flags[mode] | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError('An existing product is not a regular file.')
    return os.fdopen(fd, mode)


@dataclass(frozen=True)
class Product:
    path: tuple
    size: int
    stamp: str
    directory: bool = False

    @property
    def name(self):
        return self.path[-1]


class MountedWorks:
    def __init__(self, fd):
        self.fd = fd

    @contextmanager
    def directory(self, parts):
        from contextlib import ExitStack
        with ExitStack() as stack:
            fd = self.fd
            for part in parts:
                fd = stack.enter_context(folder(fd, part))
            yield fd

    def listing(self, parts):
        with self.directory(parts) as fd:
            with os.scandir(fd) as rows:
                result = []
                for index, entry in enumerate(rows):
                    if index >= 4096:
                        raise OSError('The native directory exceeds the supported inventory size.')
                    if not name_ok(entry.name):
                        continue
                    detail = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(detail.st_mode) or stat.S_ISREG(detail.st_mode):
                        result.append(Product((*parts, entry.name), detail.st_size, str(detail.st_mtime_ns),
                                              stat.S_ISDIR(detail.st_mode)))
            return result

    @contextmanager
    def read(self, product):
        with self.directory(product.path[:-1]) as fd, file_at(fd, product.name) as stream:
            before = os.fstat(stream.fileno())
            if (before.st_size, str(before.st_mtime_ns)) != (product.size, product.stamp):
                raise OSError('The native product changed. Discover again after saving completes.')
            yield stream.read
            after = os.fstat(stream.fileno())
            if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise OSError('The native product changed during transfer.')


@contextmanager
def onboard_share(host):
    """Use the owner's read-only SMB client, falling back to the user-session GVfs mount."""
    host = str(IPv4Address(host))
    if shutil.which('smbclient'):
        yield SambaWorks(host)
        return
    gio = shutil.which('gio')
    runtime = Path('/run/user') / str(os.getuid())
    if not gio or not runtime.is_dir():
        raise OSError('Mount the telescope image share or enable a user-session SMB client.')
    path = runtime / 'gvfs' / f'smb-share:server={host},share=emmc%20images'
    if not path.is_dir():
        try:
            result = subprocess.run([gio, 'mount', '--anonymous', f'smb://{host}/EMMC%20Images'],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=12)
        except subprocess.TimeoutExpired as error:
            raise OSError('The telescope image share did not respond.') from error
        if result.returncode and not path.is_dir():
            raise OSError('Guest access to the telescope image share is unavailable. Check Wi-Fi and file sharing.')
    with anchored(path) as (fd, filesystem):
        if filesystem[1] != 'fuse.gvfsd-fuse' or Path(filesystem[0]) != runtime / 'gvfs':
            raise OSError('The telescope share is not on the active user-session SMB mount.')
        yield MountedWorks(fd)


class SambaWorks:
    def __init__(self, host):
        cmd = shutil.which('smbclient')
        if not cmd:
            raise OSError('Use a mounted EMMC Images share, or make smbclient available on this host.')
        self.command = [cmd, '//'+str(IPv4Address(host))+'/EMMC Images', '-N', '-t', '8', '-E', '-d', '0']
        self.env = dict(os.environ, LC_ALL='C.UTF-8')
        self.reported_capacity = None

    def listing(self, parts):
        query = '\\'.join(parts)+'\\*'
        try:
            result = subprocess.run([*self.command, '-c', f'ls "{query}"'], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=15, env=self.env)
        except subprocess.TimeoutExpired as error:
            raise OSError('The telescope image share did not respond.') from error
        raw = result.stderr.decode('utf-8', 'replace')
        if result.returncode or 'NT_STATUS_' in raw or len(raw) > CHUNK:
            raise OSError('The telescope image share could not be listed.')
        lines = raw.splitlines()
        self.reported_capacity = share_capacity(lines)
        entries = []
        for line in lines:
            matched = SMB_ROW.match(line)
            if matched:
                name, flags, size, stamp = matched.groups()
                if name_ok(name):
                    entries.append(Product((*parts,name),int(size),stamp,'D' in flags))
        if len(entries) > 4096:
            raise OSError('The native directory exceeds the supported inventory size.')
        return entries

    @contextmanager
    def read(self, product):
        remote = '\\'.join(product.path)
        with subprocess.Popen([*self.command, '-c', f'get "{remote}" "-"'], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=self.env) as child:
            def block(size):
                if not select.select([child.stdout], [], [], 12)[0]:
                    raise OSError('The telescope stopped responding. Retry to resume preservation.')
                return os.read(child.stdout.fileno(), size)
            try:
                yield block
                if child.wait(timeout=15):
                    raise OSError('The telescope did not complete the transfer.')
                if product not in self.listing(product.path[:-1]):
                    raise OSError('The native product changed during transfer. Discover again.')
            except subprocess.TimeoutExpired as error:
                raise OSError('The telescope did not complete the transfer.') from error
            finally:
                if child.poll() is None:
                    child.kill()


def discover(source, origin, stop=None):
    deadline = monotonic()+90
    directories = {p.name for p in source.listing(WORKS) if p.directory}
    if len(directories) > 256:
        raise OSError('Too many native target folders for a single scan.')
    discoveries = {}
    for target in sorted({n.removesuffix('_sub') for n in directories}):
        if monotonic()>deadline:
            raise OSError('Native discovery exceeded its time budget. Check the share and try again.')
        if stop and stop.is_set():
            raise InterruptedError('Discovery paused. Discover native sessions to retry.')
        stacks = source.listing((*WORKS, target)) if target in directories else []
        subs = source.listing((*WORKS,target+'_sub')) if target+'_sub' in directories else []
        pairs = {p.name:p for p in stacks if not p.directory}
        originals = defaultdict(list)
        for product in subs:
            basename = Path(product.name)
            matched = STAMP.fullmatch(basename.stem.removeprefix('Light_'))
            if not product.directory and product.name.startswith('Light_') and basename.suffix.lower() in FITS and matched:
                originals[matched['target']].append((matched['stamp'], product))
        prior = {}
        for product in sorted(stacks, key=lambda p:p.name):
            basename = Path(product.name)
            stack = STACK.fullmatch(basename.stem)
            if product.directory or basename.suffix.lower() not in FITS or not stack:
                continue
            label = STAMP.fullmatch(stack[2])
            if not label:
                continue
            prior.setdefault(label['target'], []).append((label['stamp'], int(stack[1]), product))
        def add(label, stamp, products, expected, kind, stack_key=''):
            key = 'native-'+identity([origin,target,label,stamp,kind,stack_key])
            discoveries[key] = dict(id=key, name=target+' · '+stamp, date=stamp, products=products,
                                   expected=expected, originals=sum(p.path[-2].endswith('_sub') for p in products),
                                   kind=kind, target=target)
        for label, stacks in prior.items():
            previous = ''
            for stamp, expected, product in sorted(stacks,key=lambda row:(row[0],row[2].name)):
                subs_for_stack = [p for date,p in sorted(originals[label],key=lambda row:(row[0],row[1].name)) if previous < date <= stamp]
                originals[label] = [(date,p) for date,p in originals[label] if date > stamp]
                previous = stamp
                paired = list(subs_for_stack) if len(subs_for_stack) <= expected else []
                if not paired and subs_for_stack:
                    add(label,stamp,subs_for_stack,None,'unpaired')
                thumbs = [pairs[Path(product.name).stem+s] for s in PHOTO if Path(product.name).stem+s in pairs]
                add(label,stamp,[*paired,product,*thumbs],expected,'stack',product.name)
        for label, products in originals.items():
            by_day = defaultdict(list)
            for date, product in products:
                by_day[date[:8]].append(product)
            for day, remainder in by_day.items():
                add(label,day,remainder,None,'unpaired')
        if len(discoveries)>512:
            raise OSError('Native inventory exceeds the supported collection limit.')
    return discoveries


def validate(stream, product):
    suffix = Path(product.name).suffix.lower()
    if suffix in FITS:
        from astropy.io import fits
        if product.size % 2880:
            raise ValueError('FITS block length is incomplete.')
        with fits.open(stream, memmap=False, lazy_load_hdus=False, do_not_scale_image_data=True) as image:
            image.verify('exception')
            valid = False
            for hdu in image:
                info = hdu.fileinfo()
                if info['datLoc'] + info['datSpan'] > product.size:
                    raise ValueError('FITS pixel blocks are incomplete.')
                valid |= hdu.header.get('NAXIS', 0) >= 2
                if 'CHECKSUM' in hdu.header and hdu.verify_checksum() != 1:
                    raise ValueError('FITS checksum does not match.')
                if 'DATASUM' in hdu.header and hdu.verify_datasum() != 1:
                    raise ValueError('FITS data checksum does not match.')
            if not valid:
                raise ValueError('The file is not an astronomical FITS image.')
    else:
        from cv2 import IMREAD_REDUCED_COLOR_4, imdecode
        import numpy
        if product.size > 16 * CHUNK:
            raise ValueError('Native JPEG exceeds the supported size.')
        raw = stream.read()
        if not raw.endswith(b'\xff\xd9') or imdecode(numpy.frombuffer(raw,numpy.uint8),IMREAD_REDUCED_COLOR_4) is None:
            raise ValueError('Native JPEG is incomplete or invalid.')


def verified_copy(source, product, parent, stop, report):
    if not 0 < product.size <= MAX_PRODUCT:
        raise ValueError('Native product is empty or exceeds the supported size.')
    temp = '.'+identity([product.path,product.size,product.stamp])+'.partial'
    # Replay the source prefix on retry and compare it before appending.
    # This also works on transports without random-access SMB reads.
    try:
        with file_at(parent,product.name) as existing:
            if os.fstat(existing.fileno()).st_size != product.size:
                raise ValueError('An existing original has a different length. Existing bytes were preserved.')
            digest = file_digest(existing,'sha256').hexdigest()
    except FileNotFoundError:
        digest = None
    prefix = None
    done = 0
    source_hash = sha256()
    try:
        if digest is None:
            try:
                prefix = file_at(parent,temp)
                done = os.fstat(prefix.fileno()).st_size
            except FileNotFoundError:
                pass
        if done > product.size:
            raise ValueError('A partial transfer is longer than the native file.')
        space = os.fstatvfs(parent)
        if digest is None and space.f_bavail * space.f_frsize < product.size - done:
            raise OSError('Insufficient free space at the capture destination.')
        with source.read(product) as read:
            size = 0
            output = file_at(parent,temp,'ab') if digest is None else None
            try:
                while size < product.size:
                    if stop.is_set():
                        raise InterruptedError('Synchronization paused. Use Sync or Resume to continue.')
                    block = read(min(CHUNK,product.size-size))
                    if not block:
                        raise OSError('The transfer ended early. Partial data was retained for retry.')
                    covered = min(len(block),max(0,done-size))
                    if covered and prefix.read(covered) != block[:covered]:
                        raise OSError('The native file differed from its partial copy. Existing bytes were preserved.')
                    if output and covered < len(block):
                        output.write(block[covered:])
                    source_hash.update(block)
                    size += len(block)
                    report(size, max(0,size-done))
                if read(1):
                    raise OSError('The native product grew during transfer. Discover again after saving completes.')
                if output:
                    output.flush()
                    os.fsync(output.fileno())
            finally:
                if output:
                    output.close()
    finally:
        if prefix:
            prefix.close()
    actual = source_hash.hexdigest()
    if digest is not None:
        if actual != digest:
            raise ValueError('A same-name original differs. Existing files were preserved.')
        return actual, 0
    with file_at(parent,temp) as downloaded:
        if os.fstat(downloaded.fileno()).st_size != product.size:
            raise OSError('Local file length does not match the native product.')
        validate(downloaded,product)
    # Link the fully verified inode atomically without replacing an original.
    try:
        os.link(temp,product.name,src_dir_fd=parent,dst_dir_fd=parent,follow_symlinks=False)
    except OSError as error:
        import errno
        if error.errno not in (errno.EOPNOTSUPP,errno.EPERM):
            raise
        # Linux filesystems including some CIFS mounts expose no hard links.
        # RENAME_NOREPLACE retains the same no-clobber guarantee when supported.
        import ctypes
        call = ctypes.CDLL(None,use_errno=True).renameat2
        if call(parent,os.fsencode(temp),parent,os.fsencode(product.name),1):
            code = ctypes.get_errno()
            raise OSError(code,os.strerror(code))
    else:
        os.unlink(temp,dir_fd=parent)
    os.fsync(parent)
    return actual, product.size - done


class NativeSync:
    def __init__(self, config, profile, pulse):
        self.directory = Path(config)
        self.profile = profile
        self.pulse = pulse
        self.lock = RLock()
        self.stop = Event()
        self.worker = None
        self.state = {}
        self.inventory = {}
        self.registry = {}
        self.share_observation = None
        self.capacity_worker = None
        self.capacity_due = 0
        self.settings = dict(policy='telescope', source='', destination='', mount='')
        try:
            with anchored(self.directory) as (fd,_), file_at(fd,CONFIG) as stream:
                self.settings = json.loads(stream.read(16384))
        except FileNotFoundError:
            pass
        except (OSError,ValueError,TypeError):
            self.state = {'state':'failed','message':'Saved Storage settings could not be read.'}
        if (type(self.settings) is not dict or not {'policy','source','destination','mount'}<=set(self.settings)):
            self.settings = dict(policy='telescope', source='', destination='', mount='')
            self.state = {'state':'failed','message':'Saved Storage settings were invalid.'}
        if self.settings.get('destination'):
            self.state.setdefault('state','idle')
            if not self.state.get('message'):
                self.state['message'] = 'Check configured storage or discover native sessions.'
            # A mounted volume can block in the kernel during a network failure.
            # Keep HTTP startup and cached observing state independent of that probe.
            self.start('check')

    def save(self, value):
        policy = value.get('policy')
        if policy not in ('telescope','both'):
            raise ValueError('Choose Telescope Only or Both. Native Local Only is unavailable.')
        keys = ('source','destination','mount')
        fields = {k:value.get(k) for k in keys}
        if set(value) != {'action','policy',*keys} or any(type(v) is not str or len(v)>1024 for v in fields.values()):
            raise ValueError('Invalid Storage settings.')
        fields = {k:str(absolute(v)) if v else '' for k,v in fields.items()}
        if fields['mount'] and not fields['destination']:
            raise ValueError('Set the capture destination before its required mount.')
        if policy=='both' and not fields['destination']:
            raise ValueError('Choose a local capture destination for Both.')
        entry = dict(policy=policy, **fields)
        if fields['source']:
            with anchored(fields['source']) as (_, filesystem):
                entry['source_filesystem'] = filesystem
        if fields['destination']:
            with anchored(fields['destination'],write=True) as (_, filesystem):
                if fields['mount'] and filesystem[0]!=fields['mount']:
                    raise OSError('The specified capture mount is unavailable.')
                entry['filesystem'] = filesystem
        if fields['source'] and fields['destination']:
            source,dest = Path(fields['source']),Path(fields['destination'])
            if source.is_relative_to(dest) or dest.is_relative_to(source):
                raise ValueError('Keep the source share and local capture destination separate.')
        with anchored(self.directory) as (fd,_):
            name = '.native-preservation-'+os.urandom(8).hex()
            with file_at(fd,name,'xb') as stream:
                stream.write(json.dumps(entry).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name,CONFIG,src_dir_fd=fd,dst_dir_fd=fd)
            os.fsync(fd)
        self.settings = entry
        self.share_observation = None
        self.inventory = {}
        self.registry = {}
        self.load_registry()
        self.state = {'state':'idle','message':'Storage preferences saved.'}

    @contextmanager
    def source(self):
        settings = self.settings
        if settings['source']:
            with anchored(settings['source'],settings['source_filesystem']) as (fd,filesystem):
                record = self.profile()
                host = record['ip'] if record and record.get('source')=='alpaca' else None
                qualified = host and filesystem[1] in ('cifs','smb3') and filesystem[2]==f'//{host}/EMMC Images'
                origin = record['id'] if qualified else 'share:'+identity([settings['source'],filesystem])
                yield MountedWorks(fd), origin
        else:
            record = self.profile()
            if not record or record.get('source')!='alpaca' or record.get('model_key')!='s30-pro':
                raise ValueError('Select a configured S30 Pro or enter the mounted EMMC Images directory.')
            with onboard_share(record['ip']) as share:
                yield share, record['id']

    @contextmanager
    def destination(self, *, write=False):
        settings = self.settings
        if not settings['destination']:
            raise ValueError('Choose a local capture destination in Storage settings.')
        with anchored(settings['destination'],settings['filesystem'],write=write) as (fd,_):
            yield fd

    def capacity(self):
        try:
            with self.destination() as fd:
                fs = os.fstatvfs(fd)
                return dict(available=True, available_bytes=fs.f_bavail*fs.f_frsize,total_bytes=fs.f_blocks*fs.f_frsize)
        except (OSError,ValueError):
            return {'available':False}

    def snapshot(self):
        with self.lock:
            rows = [{k:row[k] for k in ('id','name','date','kind','expected','originals')} |
                    {'products':len(row['products']), 'preserved':row['id'] in self.registry}
                    for row in self.inventory.values()]
            rows.sort(key=lambda row:(row['date'],row['name']),reverse=True)
            result = dict(settings={k:self.settings[k] for k in ('policy','source','destination','mount')},
                          sessions=rows, busy=bool(self.worker and self.worker.is_alive()), **self.state)
        return result

    def storage_observation(self, profile_id):
        with self.lock:
            reading = self.share_observation
            return dict(reading) if reading and reading['profile_id'] == profile_id else None

    def refresh_share_capacity(self, profile):
        """Schedule one read-only SMB capacity query independently of the Alpaca wire."""
        from time import monotonic
        if profile.get('model_key') != 's30-pro':
            return
        with self.lock:
            if (monotonic() < self.capacity_due or self.capacity_worker and self.capacity_worker.is_alive()
                    or self.worker and self.worker.is_alive()):
                return
            self.capacity_due = monotonic() + 60
            self.capacity_worker = Thread(target=self._read_share_capacity,args=(profile,),
                                          daemon=True,name='telescope-share-capacity')
            self.capacity_worker.start()

    def _read_share_capacity(self, profile):
        try:
            with onboard_share(profile['ip']) as share:
                if isinstance(share, SambaWorks):
                    share.listing(())
                    capacity = share.reported_capacity
                else:
                    # A filesystem query on the SMB URI avoids measuring the
                    # local filesystem hosting the GVfs mount.
                    remote = f"smb://{IPv4Address(profile['ip'])}/EMMC%20Images"
                    result = subprocess.run([shutil.which('gio'), 'info', '-f', '-a',
                        'filesystem::size,filesystem::free', remote],capture_output=True,
                        text=True,timeout=10,check=True,env=dict(os.environ,LC_ALL='C.UTF-8'))
                    values = dict(re.findall(r'^\s*filesystem::(size|free):\s*(\d+)\s*$',
                                             result.stdout,re.MULTILINE))
                    capacity = dict(total_bytes=int(values['size']),available_bytes=int(values['free']))
            if capacity:
                with self.lock:
                    self.share_observation = dict(profile_id=profile['id'],
                        observed_at=datetime.now(timezone.utc).isoformat(),**capacity)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            # Keep the previous timestamp. The shared UI ages it out normally.
            return

    def telemetry(self):
        with self.lock:
            return {f'transfer_{key}':self.state[key] for key in ('state','bytes_done','bytes_total','bytes_written','file_count','files')
                    if key in self.state}

    def event(self, code, detail=None):
        if self.pulse:
            self.pulse.event('sync-'+code,detail)

    def action(self, request):
        action = request.get('action')
        with self.lock:
            if action=='pause' and set(request)=={'action'}:
                self.stop.set()
            elif self.worker and self.worker.is_alive():
                raise ValueError('A native storage operation is already running.')
            elif action=='save':
                self.save(request)
            elif action in ('discover','check') and set(request)=={'action'}:
                self.start(action)
            elif action=='sync' and set(request)=={'action','id'} and request['id'] in self.inventory:
                self.start(action,request['id'])
            else:
                raise ValueError('Discover a verified session, then select it to sync.')
        return self.snapshot()

    def start(self, action, key=None):
        self.stop = Event()
        self.state = {'state':'running','message':{'check':'Checking capture destination…','discover':'Discovering onboard sessions…',
                                                  'sync':'Preserving native files…','auto':'Finding the newly saved stack…'}[action]}
        self.worker = Thread(target=self.run,args=(action,key),daemon=True,name='native-preservation')
        self.worker.start()

    def automatic(self, target, windows, profile_id):
        # Called only after a native stack stop receipt. Never join or interrupt acquisition.
        if self.settings['policy']!='both':
            return
        if not self.lock.acquire(blocking=False):
            self.event('deferred')
            return
        try:
            if self.worker and self.worker.is_alive():
                self.event('deferred')
                return
            self.start('auto',(target,windows,profile_id))
        finally:
            self.lock.release()

    def run(self, action, key):
        try:
            cap = self.capacity()
            if action=='check':
                if cap['available']:
                    self.load_registry()
                status = dict(state='idle' if cap['available'] else 'failed', capacity=cap,
                              message='Capture destination is available.' if cap['available'] else 'Capture destination unavailable. Check Storage settings.')
            else:
                with self.source() as (source,origin):
                    if action in ('discover','auto'):
                        inventory = discover(source,origin,self.stop)
                        with self.lock:
                            self.inventory = inventory
                            capacity = getattr(source, 'reported_capacity', None)
                            self.share_observation = dict(
                                profile_id=origin, observed_at=datetime.now(timezone.utc).isoformat(),
                                **capacity) if capacity else None
                    if action=='auto':
                        target, windows, profile_id = key
                        normal = lambda name: ''.join(c for c in name.casefold() if c.isalnum())
                        matches = [row for row in self.inventory.values() if row['kind']=='stack'
                                   and normal(row['target'])==normal(target)
                                   and any(start <= row['date'] <= end for start,end in windows)]
                        if origin!=profile_id or len(matches)!=1:
                            self.event('deferred')
                            raise ValueError('A unique newly saved stack could not be identified. Discover and sync it manually.')
                        key = matches[0]['id']
                    if action=='discover':
                        status = dict(state='idle',message=f'{len(self.inventory)} native sessions found.',capacity=cap)
                    else:
                        self.event('started')
                        totals = self.copy(source,origin,self.inventory[key])
                        status = dict(state='complete',message='Native products verified and available in the Library.',
                                      capacity=self.capacity(), **totals)
                        self.event('complete', {'bytes':totals['bytes_written'], 'accepted':totals['files']})
        except InterruptedError as error:
            status = dict(state='paused',message=str(error))
            self.event('deferred')
        except (OSError,RuntimeError,ValueError,ImportError,KeyError) as error:
            with self.lock:
                self.share_observation = None
            status = dict(state='failed',message=str(error) if not isinstance(error,OSError) or not error.errno
                          else 'Native storage or transfer is unavailable. Existing originals were preserved.')
            self.event('failed')
        with self.lock:
            self.state = status

    def copy(self, source, origin, row):
        downloaded = []
        metadata = {}
        previous = {(p['group'],p['file']):p for p in self.registry.get(row['id'],{}).get('products',())}
        planned = sum(p.size for p in row['products'])
        completed = 0
        written = 0
        with self.destination(write=True) as fd, folder(fd,'native-products',create=True) as root, folder(root,row['id'],create=True) as session:
            for index, product in enumerate(row['products']):
                if self.stop.is_set():
                    raise InterruptedError('Synchronization paused. Use Sync or Resume to continue.')
                group = 'originals' if product.path[-2].endswith('_sub') else 'stack'
                def progress(size,added):
                    with self.lock:
                        self.state.update(bytes_done=completed+size, bytes_total=planned, files=index,
                                          file_count=len(row['products']), bytes_written=written+added)
                with folder(session,group,create=True) as output:
                    # Check the remote listing once more before publication; SMB files may
                    # be appended while a native save is still being finalized.
                    recorded = previous.get((group,product.name))
                    try:
                        if not recorded or recorded['size']!=product.size or recorded['source_stamp']!=product.stamp:
                            raise FileNotFoundError()
                        with file_at(output,product.name) as existing:
                            digest = file_digest(existing,'sha256').hexdigest()
                        if digest != recorded['sha256']:
                            raise ValueError('A preserved original no longer matches its receipt.')
                        copied = 0
                    except FileNotFoundError:
                        digest, copied = verified_copy(source,product,output,self.stop,progress)
                    if group=='stack' and Path(product.name).suffix.lower() in FITS:
                        from .recorded_sky import native_stack_metadata
                        with file_at(output,product.name) as saved:
                            metadata = native_stack_metadata(saved)
                completed += product.size
                written += copied
                downloaded.append(dict(group=group,file=product.name,size=product.size,source_stamp=product.stamp,
                                       source_path=list(product.path),sha256=digest))
            manifest = {k:row[k] for k in ('id','name','date','kind','expected','originals','target')}
            manifest.update(origin=origin,products=downloaded,metadata=metadata)
            draft = '.manifest-'+os.urandom(8).hex()
            with file_at(session,draft,'xb') as stream:
                stream.write(json.dumps(manifest).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(draft,'manifest.json',src_dir_fd=session,dst_dir_fd=session)
            os.fsync(session)
        with self.lock:
            self.registry[row['id']] = manifest
        return dict(bytes_done=completed,bytes_total=planned,files=len(downloaded),file_count=len(downloaded),bytes_written=written)

    def load_registry(self):
        try:
            with self.destination() as fd, folder(fd,'native-products') as root, os.scandir(root) as entries:
                for index, item in enumerate(entries):
                    if index>=512:
                        break
                    if not re.fullmatch(r'native-[a-f0-9]{24}',item.name):
                        continue
                    try:
                        with folder(root,item.name) as session, file_at(session,'manifest.json') as stream:
                            row = json.loads(stream.read(2*CHUNK))
                        if row['id']==item.name and type(row['name']) is str and type(row['products']) is list:
                            self.registry[item.name] = row
                    except (ValueError,KeyError,TypeError,OSError):
                        continue
        except (OSError,ValueError):
            pass

    def collections(self):
        # Existing records are replaced atomically and never mutated in place.
        return list(self.registry.values())

    def mounted(self):
        return bool(self.settings.get('filesystem') and tuple(self.settings['filesystem']) in mounts().values())

    def paths(self, row):
        root = Path(self.settings['destination'])/'native-products'/row['id']
        products = {}
        for p in row['products']:
            if p['group']=='stack' and name_ok(p['file']):
                kind = 'fits' if Path(p['file']).suffix.lower() in FITS else 'preview'
                products[kind] = root/'stack'/p['file']
        return root/'originals',products

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(20)
        if self.capacity_worker:
            self.capacity_worker.join(1)

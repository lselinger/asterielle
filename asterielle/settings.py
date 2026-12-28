# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validated local alpha settings. No listener changes or telescope authority."""
from contextlib import contextmanager
from copy import deepcopy
import fcntl
from .branding import NAME
from .evidence_revision import EvidenceRevision
import json
import math
import os
from pathlib import Path
import secrets
import stat
from threading import RLock
import uuid
from zoneinfo import ZoneInfoNotFoundError

from .observing_time import site_zone

ROOT=Path(__file__).resolve().parent.parent


def timezone_name(value):
    if not isinstance(value,str) or not 1<=len(value)<=80: raise ValueError('IANA timezone required')
    try: site_zone(value)
    except (ValueError,ZoneInfoNotFoundError): raise ValueError('Unknown IANA timezone') from None
    return value


def suggested_timezone():
    candidates=[os.environ.get('TZ','')]
    try:
        resolved=str(Path('/etc/localtime').resolve())
        if '/zoneinfo/' in resolved:candidates.append(resolved.split('/zoneinfo/',1)[1])
        candidates.append(Path('/etc/timezone').read_text().strip())
    except OSError: pass
    for name in candidates:
        try:return timezone_name(name)
        except ValueError:pass
    return None


def text(value,limit,label):
    if not isinstance(value,str) or not value.strip() or len(value)>limit or any(ord(c)<32 for c in value):
        raise ValueError(f'{label} needs 1–{limit} printable characters')
    return value


def validate_site(site):
    fields={'id','name','latitude','longitude','elevation_m','timezone'}
    if not isinstance(site,dict) or set(site)!=fields:raise ValueError('Invalid site fields')
    try:
        if str(uuid.UUID(site['id']))!=site['id']:raise ValueError()
    except (ValueError,TypeError,AttributeError):raise ValueError('Site ID must be a canonical UUID') from None
    text(site['name'],80,'Site name');timezone_name(site['timezone'])
    for field,low,high in [('latitude',-90,90),('longitude',-180,180),('elevation_m',-500,9000)]:
        value=site[field]
        if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
            raise ValueError(f'{field} must be finite and between {low} and {high}')
    return site


def defaults():
    return {'schema_version':2,'revision':0,'completed':False,'observatory_name':f'{NAME} Observatory',
            'startup_mode':'simulator','listener':{'mode':'loopback','address':'127.0.0.1','port':8765,'all_confirmed':False,'protocol':'http','http_acknowledged':False,'certificate_id':None},
            'sites':[],'active_site_id':None,'experience_level':'beginner','welcome_mode':None,
            'check_availability':False}


def validate(value):
    if isinstance(value,dict) and type(value.get('schema_version')) is int and value['schema_version']==1:
        old_fields=set(defaults())-{'experience_level','welcome_mode','check_availability'}
        if set(value)!=old_fields:raise ValueError('Invalid legacy settings fields; original preserved')
        if value.get('completed') and not value.get('sites'):raise ValueError('Invalid legacy site configuration; original preserved')
        value=dict(deepcopy(value),schema_version=2,experience_level='advanced',welcome_mode=None,check_availability=False)
    if not isinstance(value,dict) or set(value)!=set(defaults()) or type(value['schema_version']) is not int or value['schema_version']!=2:
        raise ValueError('Unsupported settings schema; original settings preserved')
    if type(value['revision']) is not int or not 0<=value['revision']<=2**53-1 or type(value['completed']) is not bool:
        raise ValueError('Invalid settings revision/completion')
    text(value['observatory_name'],80,'Observatory name')
    if value['startup_mode']!='simulator':raise ValueError('Only simulator-first startup is available')
    from .listener import validate_listener
    value=deepcopy(value);value['listener']=validate_listener(value['listener'])
    if not isinstance(value['sites'],list) or len(value['sites'])>30:raise ValueError('At most 30 sites supported')
    for site in value['sites']:validate_site(site)
    ids=[s['id'] for s in value['sites']]
    if len(set(ids))!=len(ids) or value['active_site_id'] is not None and value['active_site_id'] not in ids:
        raise ValueError('Invalid active site or duplicate identity')
    if value['experience_level'] not in ('beginner','intermediate','advanced') or value['welcome_mode'] not in (None,'live','simulator') or type(value['check_availability']) is not bool:
        raise ValueError('Invalid experience or connection preference')
    if value['check_availability'] and value['welcome_mode']!='live':raise ValueError('Availability checks require an explicitly selected live experience')
    if value['completed'] and not ids and value['welcome_mode'] is None:raise ValueError('Choose a site, or explicitly continue without one in guided setup')
    return value


class Conflict(ValueError):pass


class SettingsStore:
    stage = '.settings-save.pending'
    stage_owner = '.settings-save.owner'
    published = 'config.json'

    def __init__(self,directory=None):
        from .storage import default_config
        self.directory=Path(directory) if directory is not None else default_config()
        self.path=self.directory/'config.json'
        self.evidence_revision = EvidenceRevision.for_path(self.directory)
        self.csrf=secrets.token_urlsafe(32)
        self.lock=RLock()

    def read(self):
        if self.directory.is_symlink():raise ValueError('Symlink data directory refused; original preserved')
        try:metadata=self.path.lstat()
        except FileNotFoundError:return defaults(),'missing'
        if not stat.S_ISREG(metadata.st_mode):raise ValueError('Settings must be a regular non-symlink file; original preserved')
        if metadata.st_size>65536:raise ValueError('Settings file exceeds 64 KiB; original preserved')
        fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):raise ValueError('Invalid settings file type')
            raw=source.read(65537)
        if len(raw)>65536:raise ValueError('Settings file exceeds 64 KiB; original preserved')
        return validate(json.loads(raw)), 'configured'

    def snapshot(self):
        with self.lock:
            try:config,status=self.read();error=None
            except (ValueError,OSError) as exc:config=None;status='recovery_required';error=str(exc)
            return {'config':config,'status':status,'error':error,'csrf_token':self.csrf,
                    'suggested_timezone':suggested_timezone(),'physical_control':False}

    @contextmanager
    def writer(self):
        """Use an OS-released lock on the private config directory."""
        from .config_paths import directory_fd

        with self.lock:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = directory_fd(self.directory)
            try:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Conflict('Another settings operation is in progress. Retry after it finishes.') from None
                yield fd
            finally:
                os.close(fd)

    @staticmethod
    def stage_identity(info):
        return [info.st_dev, info.st_ino]

    def clear_stage(self, fd):
        """Reclaim a stage only when its recorded identity matches."""
        collision = Conflict('Settings staging ownership could not be verified. '
                             'Stop this profile and back up and inspect its staging files before retrying.')

        def entry(name):
            try:
                return os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return None

        def private(info):
            return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                    and not info.st_mode & 0o077)

        stage = entry(self.stage)
        owner = entry(self.stage_owner)
        if stage is None and owner is None:
            return
        if owner is None or not private(owner):
            raise collision
        identity = self.stage_identity(owner)
        if stage is not None:
            if not private(stage) or self.stage_identity(stage) != identity:
                raise collision
            os.unlink(self.stage, dir_fd=fd)
        else:
            # After a rename, the ownership link still pins the published
            # inode. A link without a stage or known publication is ambiguous.
            from re import fullmatch

            names = (name for name in os.listdir(fd)
                     if name == self.published or self.stage == SettingsStore.stage
                     and fullmatch(r'config\.revision-[0-9]+(?:\.recovered)?\.json', name))
            if not any(info is not None and private(info) and self.stage_identity(info) == identity
                       for info in map(entry, names)):
                raise collision
        os.unlink(self.stage_owner, dir_fd=fd)
        os.fsync(fd)

    def publish(self, fd, name, content, *, replace=False):
        raw = os.open(self.stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                      0o600, dir_fd=fd)
        owned = False
        try:
            with os.fdopen(raw, 'wb') as stream:
                # Anchor the inode before writing bytes. A name alone (or a
                # reused inode number after deletion) cannot prove ownership.
                os.link(self.stage, self.stage_owner, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                owned = True
                os.fsync(fd)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if replace:
                os.replace(self.stage, name, src_dir_fd=fd, dst_dir_fd=fd)
            else:
                os.link(self.stage, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            os.fsync(fd)
        finally:
            if owned:
                self.clear_stage(fd)
            else:
                # In this process these O_EXCL creations are still ours.
                os.unlink(self.stage, dir_fd=fd)

    def preserve_previous(self, fd, revision, original):
        name = f'config.revision-{revision}.json'
        for suffix in ('', '.recovered'):
            backup = self.directory / (name if not suffix else f'config.revision-{revision}{suffix}.json')
            try:
                info = backup.lstat()
            except FileNotFoundError:
                self.publish(fd, backup.name, original)
                return
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                break
            with os.fdopen(os.open(backup, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
                data = stream.read(65537)
            if data == original:
                return
            if suffix or not original.startswith(data):
                break
            # Older versions could leave a truncated exclusive backup. Keep
            # those bytes and publish a separately named verified backup.
        raise Conflict('Existing backup differs. The current settings and backup were retained.')

    def save(self, candidate):
        candidate = deepcopy(validate(candidate))
        with self.writer() as fd:
            entries = os.listdir(fd)
            if 'reset.pending.json' in entries:
                raise Conflict('Finish the developer reset before saving settings')
            if 'settings.lock' in entries:
                raise Conflict('A legacy settings lock requires offline inspection before saving.')
            previous, status = self.read()
            if candidate['revision'] != previous['revision']:
                raise Conflict('Settings changed elsewhere; reload before saving')
            if not {s['id'] for s in previous['sites']} <= {s['id'] for s in candidate['sites']}:
                raise ValueError('Existing sites cannot be removed by this alpha settings flow')
            if candidate['revision'] >= 2**53-1:
                raise Conflict('Settings revision exhausted; preserve original and migrate explicitly')
            self.clear_stage(fd)
            if status == 'configured':
                self.preserve_previous(fd, previous['revision'], self.path.read_bytes())
            candidate['revision'] += 1
            content = (json.dumps(candidate, allow_nan=False, indent=2) + '\n').encode()
            if len(content) > 65536:
                raise ValueError('Settings exceed the 64 KiB limit')
            with self.evidence_revision.changing():
                self.publish(fd, 'config.json', content, replace=True)
            return candidate

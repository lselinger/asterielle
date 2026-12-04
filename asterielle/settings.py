# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validated local alpha settings. No listener changes or telescope authority."""
from copy import deepcopy
from .branding import NAME
import json
import math
import os
from pathlib import Path
import secrets
import stat
import tempfile
from threading import RLock
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT=Path(__file__).resolve().parent.parent


def timezone_name(value):
    if not isinstance(value,str) or not 1<=len(value)<=80: raise ValueError('IANA timezone required')
    try: ZoneInfo(value)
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
    def __init__(self,directory=None):
        from .storage import default_config
        self.directory=Path(directory) if directory is not None else default_config()
        self.path=self.directory/'config.json'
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

    def save(self,candidate):
        candidate=deepcopy(validate(candidate))
        with self.lock:
            if (self.directory/'reset.pending.json').exists() or (self.directory/'reset.pending.json').is_symlink():
                raise Conflict('Finish the developer reset before saving settings')
            if self.directory.is_symlink():raise ValueError('Symlink data directory refused')
            self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
            # Exclusive cross-process write lock; never remove a pre-existing lock.
            lock_path=self.directory/'settings.lock'
            try:fd=os.open(lock_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            except FileExistsError:raise Conflict('Settings write in progress or interrupted; inspect settings.lock before retrying') from None
            os.close(fd)
            temporary=None
            try:
                previous,status=self.read()
                if candidate['revision']!=previous['revision']:raise Conflict('Settings changed elsewhere; reload before saving')
                if not {s['id'] for s in previous['sites']} <= {s['id'] for s in candidate['sites']}:
                    raise ValueError('Existing sites cannot be removed by this alpha settings flow')
                if status=='configured':
                    backup=self.directory/f'config.revision-{previous["revision"]}.json'
                    # Backups cannot overwrite existing user files.
                    if backup.exists():
                        if backup.is_symlink() or backup.read_bytes()!=self.path.read_bytes():raise Conflict('Existing backup differs; original and backup retained')
                    else:
                        with backup.open('xb') as out:
                            os.chmod(backup,0o600);out.write(self.path.read_bytes());out.flush();os.fsync(out.fileno())
                if candidate['revision']>=2**53-1:raise Conflict('Settings revision exhausted; preserve original and migrate explicitly')
                candidate['revision']+=1
                with tempfile.NamedTemporaryFile(mode='w',dir=self.directory,prefix='.config-',delete=False) as out:
                    temporary=Path(out.name);os.chmod(temporary,0o600)
                    json.dump(candidate,out,allow_nan=False,indent=2);out.write('\n');out.flush();os.fsync(out.fileno())
                os.replace(temporary,self.path);temporary=None
                directory_fd=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY)
                try:os.fsync(directory_fd)
                finally:os.close(directory_fd)
                return candidate
            finally:
                if temporary is not None:temporary.unlink(missing_ok=True)
                lock_path.unlink()

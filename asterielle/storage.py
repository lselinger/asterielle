# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit runtime locations; preserve legacy installations without relocation."""
from dataclasses import dataclass, asdict
import json
import os
from pathlib import Path
import re
import stat

from .branding import ID

ROOT=Path(__file__).resolve().parent.parent
NAMES=('config','data','images','cache','logs','security')

def xdg(name,fallback):
    p=Path(os.environ.get(name,str(Path.home()/fallback)))
    if not p.is_absolute():raise ValueError(name+' must be absolute')
    canonical=p/ID
    legacy=p/'openseestar'
    return legacy if not canonical.exists() and legacy.exists() else canonical

def default_config():
    explicit=os.environ.get('ASTERIELLE_CONFIG_DIR') or os.environ.get('OPENSEESTAR_CONFIG_DIR')
    if explicit:return absolute(explicit)
    for local in (ROOT/'.asterielle',ROOT/'.openseestar'):
        if local.exists():return local
    return xdg('XDG_CONFIG_HOME','.config')

def absolute(value):
    p=Path(value).expanduser()
    if not p.is_absolute() or p in (Path('/'),Path.home(),Path('/tmp')) or any(ord(c)<32 for c in str(p)):
        raise ValueError('Choose a dedicated absolute Asterielle directory')
    return p

@dataclass(frozen=True)
class Paths:
    config:Path
    data:Path
    images:Path
    cache:Path
    logs:Path
    security:Path

    @classmethod
    def defaults(cls):
        data=xdg('XDG_DATA_HOME','.local/share');state=xdg('XDG_STATE_HOME','.local/state')
        return cls(xdg('XDG_CONFIG_HOME','.config'),data,data/'captures',xdg('XDG_CACHE_HOME','.cache'),state/'logs',data/'https')

    @classmethod
    def read(cls,config):
        config=Path(config).absolute();path=config/'storage.json'
        try:
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        except FileNotFoundError:
            # Explicit/legacy alpha directories retain their colocated contents.
            if config==xdg('XDG_CONFIG_HOME','.config'):return cls.defaults()
            return cls(config,config,config/'captures',config/'cache',config/'logs',xdg('XDG_DATA_HOME','.local/share')/'https')
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_size>16384:raise ValueError('Unsafe storage manifest; original preserved')
            value=json.loads(os.read(fd,16385))
        finally:os.close(fd)
        if type(value) is not dict or set(value)!={'version',*NAMES} or value['version']!=1:raise ValueError('Unsupported storage manifest')
        result=cls(**{name:absolute(value[name]) for name in NAMES})
        if result.config!=config:raise ValueError('Storage manifest configuration anchor differs')
        return result

    def json(self):return {'version':1,**{k:str(v) for k,v in asdict(self).items()}}

    def check_existing(self):
        """Read-only installer preflight; identify the selected area, never chmod it."""
        from .config_paths import directory_fd
        import shlex
        errors=[]
        for name in NAMES:
            path=getattr(self,name)
            try:fd=directory_fd(path)
            except FileNotFoundError:continue
            except OSError:
                errors.append(f'{name.capitalize()} directory {path}: inaccessible or contains a symlink; original preserved')
                continue
            try:info=os.fstat(fd)
            finally:os.close(fd)
            mode=stat.S_IMODE(info.st_mode)
            if info.st_uid!=os.getuid():
                errors.append(f'{name.capitalize()} directory {path}: owner UID {info.st_uid}, expected {os.getuid()}; choose a directory owned by your user')
            elif mode!=0o700:
                errors.append(f'{name.capitalize()} directory {path}: permissions {mode:04o}, expected 0700. To make this directory private: chmod 700 -- {shlex.quote(str(path))} (not recursive)')
        if errors:raise ValueError('Storage permission check failed:\n'+'\n'.join(errors))

    def prepare(self):
        self.check_existing()
        from .https_certificates import private_directory
        for p in set(asdict(self).values()):
            fd=private_directory(p);os.close(fd)
        path=self.config/'storage.json';body=json.dumps(self.json(),indent=2)+'\n'
        if path.exists():
            if self.read(self.config)!=self:raise ValueError('Existing storage paths differ; no relocation or overwrite')
        else:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'w') as f:f.write(body)


def mounts():
    def decode(field):
        return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), field)
    rows = {}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        front, back = [side.split() for side in line.split(' - ', 1)]
        rows[front[0]] = (decode(front[4]), back[0], decode(back[1]))
    return rows


def mount_identity(fd):
    with open(f'/proc/self/fdinfo/{fd}') as stream:
        key = next(line.split()[1] for line in stream if line.startswith('mnt_id:'))
    return mounts()[key]


def area_fd(config,name,*,create=False):
    """Reuse descriptor anchoring; never use symlinks to redirect scientific storage."""
    from .config_paths import directory_fd
    paths=Paths.read(config)
    if name=='captures':path=paths.images
    elif name=='imaging_sessions':path=paths.data/name
    else:raise ValueError('Unknown storage area')
    if create:
        from .https_certificates import private_directory
        fd=private_directory(path);os.close(fd)
    return directory_fd(path)

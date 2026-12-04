# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded derived capability history. Restored facts never become current constraints."""
import json
import fcntl
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from .config_paths import directory_fd
from .device_registry import _unique

NAME='hardware-capabilities.json'
MAX_BYTES=512*1024


class CapabilityHistory:
    def __init__(self,directory):
        self.directory=Path(directory)
        self.rows=[]
        self.status='empty'
        self.blocked=False
        self._load()

    def _load(self):
        from .hardware_capabilities import PERSISTABLE,_typed,safe_driver
        try:
            directory=directory_fd(self.directory)
        except FileNotFoundError:return
        except (OSError,ValueError):
            self.status='unavailable';self.blocked=True;return
        try:
            try:fd=os.open(NAME,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
            except FileNotFoundError:return
            with os.fdopen(fd,'rb') as source:
                metadata=os.fstat(source.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink!=1 or metadata.st_size>MAX_BYTES:raise ValueError()
                data=json.loads(source.read(MAX_BYTES+1),object_pairs_hook=_unique)
            if type(data) is not dict or set(data)!={'schema_version','devices'} or type(data['schema_version']) is not int or data['schema_version']!=1 or type(data['devices']) is not list or len(data['devices'])>32:raise ValueError()
            seen=set()
            for row in data['devices']:
                if type(row) is not dict or set(row)!={'profile_id','model_key','verified_at','device_type','number','driver_version','facts'}:raise ValueError()
                if not re.fullmatch(r'device:[0-9a-f-]{36}',row['profile_id']) or row['model_key']!='s30-pro' or row['device_type'] not in ('camera','telescope') or type(row['number']) is not int or row['number'] not in (0,1) or not safe_driver(row['driver_version']):raise ValueError()
                if type(row['verified_at']) is not str or len(row['verified_at'])>40 or type(row['facts']) is not dict or len(row['facts'])>len(PERSISTABLE):raise ValueError()
                key=(row['profile_id'],row['device_type'],row['number'])
                if key in seen:raise ValueError()
                seen.add(key)
                for member,fact in row['facts'].items():
                    if member not in PERSISTABLE or type(fact) is not dict or set(fact)!={'value','received_at'} or type(fact['received_at']) is not str or len(fact['received_at'])>40:raise ValueError()
                    _typed(row['device_type'],member,fact['value'])
            self.rows=data['devices'];self.status='historical'
        except (OSError,ValueError,TypeError,KeyError,RecursionError):
            self.status='unavailable';self.blocked=True
        finally:os.close(directory)

    def for_device(self,record,kind,number,driver=None):
        for row in self.rows:
            if (row['profile_id'],row['device_type'],row['number'])==(record['id'],kind,number) and row['verified_at']==record['alpaca']['last_verified_at'] and (driver is None or row['driver_version']==driver):
                return dict(driver_version=row['driver_version'],state='historical',provenance='observed_hardware',facts=row['facts'])
        return {}

    def capture(self,record,projection):
        if record['model_key']!='s30-pro':return
        self._update(record,projection)

    def forget(self,key):
        self._update(None,None,remove=key)

    def _update(self,record,projection,remove=None):
        from .hardware_capabilities import PERSISTABLE
        if self.blocked:return
        directory=None;temporary='capabilities-'+uuid4().hex+'.tmp'
        try:
            directory=directory_fd(self.directory)
            fcntl.flock(directory,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self._load()
            if self.blocked:return
            rows=[row for row in self.rows if row['profile_id']!=remove]
            for device in projection['devices'] if projection else ():
                if not device['driver_version']:continue
                facts={m:dict(value=p['value'],received_at=p['received_at']) for m,p in device['properties'].items()
                       if m in PERSISTABLE and p['state']=='supported' and p['provenance']=='observed_hardware' and p['received_at']}
                if not facts:continue
                row=dict(profile_id=record['id'],model_key=record['model_key'],verified_at=record['alpaca']['last_verified_at'],
                         device_type=device['device_type'],number=device['number'],driver_version=device['driver_version'],facts=facts)
                key=(record['id'],device['device_type'],device['number'])
                existing=next((old for old in rows if (old['profile_id'],old['device_type'],old['number'])==key),None)
                if existing and existing['driver_version']==row['driver_version'] and existing['verified_at']==row['verified_at']:
                    facts=dict(existing['facts'])|facts
                    for member,old in existing['facts'].items():
                        if member not in row['facts'] or old['received_at']>row['facts'][member]['received_at']:facts[member]=old
                    row['facts']=facts
                rows=[old for old in rows if (old['profile_id'],old['device_type'],old['number'])!=key]+[row]
            rows=rows[-32:]
            if rows==self.rows:return
            data=json.dumps(dict(schema_version=1,devices=rows),allow_nan=False).encode()
            if len(data)>MAX_BYTES:self.status='unavailable';return
            try:
                info=os.stat(NAME,dir_fd=directory,follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError()
            except FileNotFoundError:pass
            fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
            with os.fdopen(fd,'wb') as out:out.write(data);out.flush();os.fsync(out.fileno())
            os.replace(temporary,NAME,src_dir_fd=directory,dst_dir_fd=directory);os.fsync(directory)
            self.rows=rows;self.status='historical'
        except (OSError,ValueError):self.status='unavailable'
        finally:
            if directory is not None:
                try:os.unlink(temporary,dir_fd=directory)
                except FileNotFoundError:pass
                except OSError:self.status='unavailable'
                os.close(directory)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Development-only, anchored, recoverable reset of enumerated configuration files."""
from copy import deepcopy
import base64
import json
import os
from pathlib import Path
import re
import secrets
import stat

from .config_paths import directory_fd
from .settings import defaults, validate, ROOT

PENDING = 'reset.pending.json'
FULL = re.compile(r'(?:config\.json|config\.revision-[0-9]+\.json|telescopes\.json|'
                  r'telescopes-v1-backup-[0-9a-f]{32}\.json|\.config-[a-zA-Z0-9_]+|'
                  r'telescopes-[a-zA-Z0-9_]+\.tmp|hardware-capabilities\.json|capabilities-[0-9a-f]{32}\.tmp)\Z')
ONBOARDING = re.compile(r'(?:config\.json|telescopes\.json|telescopes-v1-backup-[0-9a-f]{32}\.json|hardware-capabilities\.json)\Z')
MAX_FILES, MAX_BYTES = 256, 8*1024*1024


def regular(fd, name):
    metadata = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 1048576 or metadata.st_nlink!=1:
        raise ValueError('Configuration reset requires bounded regular files; symlinks are refused')
    return metadata


def read_json(fd, name):
    regular(fd, name)
    raw = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(raw, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):raise ValueError('Regular configuration file required')
        return json.loads(source.read(1048577))


def write_json(fd, name, value):
    raw = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(raw, 'w') as out:
            json.dump(value, out, allow_nan=False);out.flush();os.fsync(out.fileno())
    except BaseException:
        os.unlink(name,dir_fd=fd)
        raise


class DeveloperReset:
    def __init__(self, settings, service):
        self.settings, self.service = settings, service

    def _safe(self):
        target=Path(os.path.abspath(self.settings.directory))
        protected=[ROOT,Path('/'),Path('/tmp'),Path.home()]
        protected_trees=[ROOT/name for name in ('data','web','openseestar','asterielle','tests','scripts','requirements','.git','.venv','.wheelhouse','.aws','.codex','.agents')]
        protected_trees += [Path('/'+name) for name in ('etc','usr','opt','proc','sys','dev','boot','bin','lib','sbin')]
        if target in protected or any(target==p or p in target.parents for p in protected_trees):
            raise ValueError('Reset requires a dedicated OpenSeestar configuration directory; protected paths are refused')
        s = self.service
        if (s.directory/'hardware.lock').exists() or (s.directory/'hardware.lock').is_symlink():
            raise RuntimeError('Reset refused: a hardware operation guard exists; active/uncertain operation')
        if s._session.busy() or s._session.active or s._live.unsafe() or s._equipment.unsafe() or s._motion.unsafe() or s._native_filter.unsafe() or s._requests or s._live.marker.exists() or s._live.marker.is_symlink():
            raise RuntimeError('Reset refused: live connection ownership is active, pending or uncertain')
        if s._setup.job and s._setup.job['state'] in ('running','cancelling'):
            raise RuntimeError('Reset refused: a discovery or telemetry operation is pending')
        connections={}
        for key,snapshot in list(s._setup.telemetry.items())+list(s._live.samples.items()):
            for group in snapshot.get('groups', []):
                props=group['properties'];sample=props.get('connected',{}).get('last_success')
                identity=(key,group['key'])
                if sample and sample['received_at']>connections.get(identity,{}).get('received_at',''):
                    connections[identity]=sample
                camera=props.get('camerastate',{}).get('last_success')
                if camera and camera['value'] in (1,2,3,4):
                    raise RuntimeError('Reset refused: camera activity is unresolved')
        for key,link in s._live.links.items():
            identity=(key,'telescope:0')
            if link['observed_at'] and link['observed_at']>connections.get(identity,{}).get('received_at',''):
                connections[identity]=dict(value=link['connected'],received_at=link['observed_at'])
        if any(sample['value'] is True for sample in connections.values()):
            raise RuntimeError('Reset refused: an interface was last observed connected; reconcile it first')

    def status(self):
        pending=None
        with self.settings.lock, self.service.lock:
            try:
                fd=directory_fd(self.settings.directory)
                try:
                    if PENDING in os.listdir(fd):pending=self._read_pending(fd)
                finally:os.close(fd)
            except FileNotFoundError:pass
            try:self._safe();blocked=False
            except RuntimeError:blocked=True
            return dict(enabled=True, blocked=blocked, pending=pending,
                        browser_keys=['asterielle.planner','asterielle.planner.backup',
                                      'asterielle.theme','asterielle.theme.backup','asterielle.observatory','asterielle.environment'])

    def export(self):
        with self.settings.lock, self.service.lock:
            self._safe()
            fd=directory_fd(self.settings.directory)
            try:
                names=self._names(fd,'full');files={}
                for name in names:
                    raw=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
                    with os.fdopen(raw,'rb') as source:
                        metadata=os.fstat(source.fileno())
                        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink!=1:raise ValueError('Regular private configuration required')
                        content=source.read(1048577)
                    if len(content)>1048576 or sum(len(base64.b64decode(v)) for v in files.values())+len(content)>MAX_BYTES:
                        raise ValueError('Configuration export exceeds bounded size')
                    files[name]=base64.b64encode(content).decode()
                return dict(format='openseestar-private-config-export-v1', files=files,
                            warning='Private configuration may contain telescope addresses and observing sites. Keep this export private.')
            finally:os.close(fd)

    def _names(self, fd, scope):
        names=os.listdir(fd)
        if len(names)>1024:raise ValueError('Configuration directory exceeds bounded reset inventory')
        if any(name in names for name in ('settings.lock','telescopes.lock','hardware.lock')):
            raise RuntimeError('Configuration write lock exists; reset refused')
        if any(re.fullmatch(r'\.reset-[0-9a-f]{32}',name) for name in names):
            raise RuntimeError('Unresolved reset quarantine exists; originals preserved')
        selected=sorted(n for n in names if (FULL if scope=='full' else ONBOARDING).fullmatch(n))
        if len(selected)>MAX_FILES:raise ValueError('Too many configuration files for one reset')
        if sum(regular(fd,n).st_size for n in selected)>MAX_BYTES:raise ValueError('Configuration reset exceeds 8 MiB')
        return selected

    def _read_pending(self, fd):
        p=read_json(fd,PENDING)
        if (type(p) is not dict or set(p)!={'scope','phase','quarantine','names','ticket'}
                or p['scope'] not in ('full','onboarding') or p['phase'] not in ('prepared','committed','awaiting_browser')
                or not re.fullmatch(r'\.reset-[0-9a-f]{32}',p['quarantine'])
                or not re.fullmatch(r'[0-9a-f]{32}',p['ticket']) or type(p['names']) is not list
                or len(p['names'])>MAX_FILES or len(set(p['names']))!=len(p['names'])
                or any(type(n) is not str or not (FULL if p['scope']=='full' else ONBOARDING).fullmatch(n) for n in p['names'])):
            raise ValueError('Reset journal requires manual recovery; no files changed')
        return p

    def _phase(self, fd, pending, phase):
        value=deepcopy(pending);value['phase']=phase
        write_json(fd,'reset.pending.tmp',value)
        os.replace('reset.pending.tmp',PENDING,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        pending.update(value)

    def _finish(self, fd, pending):
        if pending['phase']=='awaiting_browser':return
        try:qfd=os.open(pending['quarantine'],os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
        except FileNotFoundError:
            self._phase(fd,pending,'awaiting_browser')
            return
        try:
            contents=os.listdir(qfd)
            if any(n not in pending['names'] for n in contents):raise ValueError('Unexpected quarantine content; reset stopped')
            for name in contents:regular(qfd,name)
            for name in contents:os.unlink(name,dir_fd=qfd)
            os.fsync(qfd)
        finally:os.close(qfd)
        os.rmdir(pending['quarantine'],dir_fd=fd)
        self._phase(fd,pending,'awaiting_browser')

    def reset(self, scope, confirmation):
        if scope not in ('full','onboarding') or confirmation != ('RESET' if scope=='full' else 'RESET ONBOARDING'):
            raise ValueError('Explicit scope confirmation required')
        with self.settings.lock, self.service.lock:
            self._safe()
            s=self.service
            try:fd=directory_fd(self.settings.directory)
            except FileNotFoundError:
                parent=directory_fd(self.settings.directory.absolute().parent)
                try:os.mkdir(self.settings.directory.name,mode=0o700,dir_fd=parent)
                finally:os.close(parent)
                fd=directory_fd(self.settings.directory)
            try:
                if PENDING in os.listdir(fd):
                    p=self._read_pending(fd)
                    if p['scope']!=scope:raise RuntimeError('Finish the existing reset scope first')
                    if p['phase']=='prepared':
                        qfd=os.open(p['quarantine'],os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                        try:
                            for name in os.listdir(qfd):
                                if name not in p['names']:raise ValueError('Unexpected reset content')
                                regular(qfd,name)
                                if name in os.listdir(fd):raise RuntimeError('Recovery would overwrite a configuration file; stopped')
                                os.rename(name,name,src_dir_fd=qfd,dst_dir_fd=fd)
                        finally:os.close(qfd)
                        os.rmdir(p['quarantine'],dir_fd=fd);os.unlink(PENDING,dir_fd=fd)
                        s._resetting=False
                        raise RuntimeError('Interrupted reset rolled back. Review and retry explicitly')
                    self._finish(fd,p)
                else:
                    names=self._names(fd,scope)
                    replacement=None
                    if scope=='onboarding':
                        config=validate(read_json(fd,'config.json')) if 'config.json' in os.listdir(fd) else defaults()
                        replacement=defaults()
                        replacement.update(sites=config['sites'],revision=config['revision']+1)
                    p=dict(scope=scope,phase='prepared',quarantine='.reset-'+secrets.token_hex(16),
                           names=names,ticket=secrets.token_hex(16))
                    locks=[];qfd=None;replacement_written=False
                    try:
                        for lock in ('settings.lock','telescopes.lock','hardware.lock'):
                            raw=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
                            os.close(raw);locks.append(lock)
                        os.mkdir(p['quarantine'],mode=0o700,dir_fd=fd)
                        qfd=os.open(p['quarantine'],os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                        write_json(fd,PENDING,p);os.fsync(fd);s._resetting=True
                        for name in names:
                            regular(fd,name)
                            os.rename(name,name,src_dir_fd=fd,dst_dir_fd=qfd)
                        if replacement is not None:
                            write_json(fd,'config.json',replacement);replacement_written=True
                        self._phase(fd,p,'committed')
                    except Exception:
                        if p['phase']=='prepared' and qfd is not None:
                            # Only remove the replacement created by this transaction.
                            if replacement_written and 'config.json' in os.listdir(fd):
                                os.unlink('config.json',dir_fd=fd)
                            for name in os.listdir(qfd):
                                regular(qfd,name)
                                if name in os.listdir(fd):raise RuntimeError('Reset rollback conflict; original retained in quarantine')
                                os.rename(name,name,src_dir_fd=qfd,dst_dir_fd=fd)
                            os.rmdir(p['quarantine'],dir_fd=fd)
                            if PENDING in os.listdir(fd):os.unlink(PENDING,dir_fd=fd)
                            s._resetting=False
                        raise
                    finally:
                        if qfd is not None:os.close(qfd)
                        for lock in locks:os.unlink(lock,dir_fd=fd)
                    self._finish(fd,p)
                # Disk transaction is committed; block all actions until browser keys are cleared.
                s._resetting=True
                for owner in s._owners.values():owner.shutdown()
                s._session.reset();s._journey.reset();s._inspector.reset()
                s._owners.clear();s._qualification.clear();s._live.links.clear();s._live.samples.clear();s._live.job=None;s._live._leases.clear()
                for owner in s._equipment.owners.values():owner.links.clear();owner.samples.clear();owner.job=None;owner._leases.clear()
                from .alpaca_motion import Motion
                s._motion=Motion(s,transport_factory=s._motion.factory)
                s._setup.current.clear();s._setup.telemetry.clear();s._setup.job=None
                s._store=s._read()
                self.settings.csrf=secrets.token_urlsafe(32)
                return dict(scope=scope,phase='awaiting_browser',ticket=p['ticket'],csrf_token=self.settings.csrf)
            finally:os.close(fd)

    def acknowledge(self, ticket):
        with self.settings.lock,self.service.lock:
            fd=directory_fd(self.settings.directory)
            try:
                p=self._read_pending(fd)
                if p['phase']!='awaiting_browser' or type(ticket) is not str or not secrets.compare_digest(ticket,p['ticket']):
                    raise ValueError('Reset browser completion ticket required')
                self._safe();os.unlink(PENDING,dir_fd=fd);os.fsync(fd)
                self.service._resetting=False
                return dict(complete=True,redirect='/welcome')
            finally:os.close(fd)

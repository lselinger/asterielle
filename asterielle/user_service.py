# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in systemd user unit management; never enables or starts on install."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parent.parent
UNIT='asterielle.service'
LEGACY_UNIT='openseestar.service'

def quote(value):
    value=str(value)
    if any(ord(c)<32 for c in value):raise ValueError('Control characters are not permitted in service paths')
    return '"'+value.replace('\\','\\\\').replace('"','\\"').replace('%','%%').replace('$','$$')+'"'

def unit_text(root=ROOT,arguments=(),*,executable=None,log=None):
    root=Path(root).resolve()
    command=' '.join(quote(v) for v in (executable or ('/bin/sh',root/'scripts/dev.sh',*arguments)))
    for value in (root,log) if log else (root,):quote(value)
    output=('StandardOutput=append:'+str(log).replace(chr(92),chr(92)*2).replace('%','%%')+'\nStandardError=inherit\n') if log else ''
    return f'''# Managed by OpenSeestar user-service setup; no credentials stored here.
[Unit]
Description=Asterielle local observatory
After=network.target

[Service]
Type=simple
WorkingDirectory={str(root).replace(chr(92),chr(92)*2).replace('%','%%')}
ExecStart={command}
KillSignal=SIGINT
TimeoutStopSec=30
SendSIGKILL=no
Restart=no
UMask=0077
{output}
[Install]
WantedBy=default.target
'''

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('setup','install','start','stop','restart','status','logs','enable','disable','uninstall','print'))
    p.add_argument('--unit')
    p.add_argument('--unit-dir',type=Path,default=Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))/'systemd/user')
    raw=list(sys.argv[1:] if argv is None else argv)
    split=raw.index('--') if '--' in raw else len(raw)
    args=raw[split+1:]
    a=p.parse_args(raw[:split])
    if a.unit is None:
        a.unit=LEGACY_UNIT if (a.unit_dir/LEGACY_UNIT).exists() and not (a.unit_dir/UNIT).exists() else UNIT
    if not a.unit.endswith('.service') or '/' in a.unit or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.@' for c in a.unit):p.error('Invalid service name')
    if args and a.action not in ('setup','install','print'):p.error('Backend arguments are only accepted during installation')
    if a.action=='setup':
        print('Asterielle works without systemd. Installation will not start it or enable login startup.')
        if input('Install the optional user service? [y/N] ').strip().lower() not in ('y','yes'):return 0
        a.action='install'
    def ctl(*parts,check=True):return subprocess.run(['systemctl','--user',*parts],check=check).returncode
    path=a.unit_dir/a.unit
    try:
        if a.action=='print':print(unit_text(arguments=args));return 0
        if a.action=='install':
            if path.exists() or path.is_symlink():raise ValueError('Unit already exists; it was preserved. Uninstall explicitly before relocating.')
            a.unit_dir.mkdir(parents=True,exist_ok=True)
            with path.open('x') as f:f.write(unit_text(arguments=args))
            path.chmod(0o600)
            ctl('daemon-reload')
            print(f'Installed {a.unit}. Not started or enabled. Use scripts/service.sh start when the existing backend is stopped.')
        elif a.action=='uninstall':
            if not path.exists():raise ValueError('No managed service file at this location')
            if not path.read_text().startswith('# Managed by OpenSeestar'):raise ValueError('Not an Asterielle-managed unit; preserved')
            ctl('stop',a.unit);ctl('disable',a.unit,check=False);path.unlink();ctl('daemon-reload')
            print('Service removed. Application data, settings and credentials were preserved.')
        elif a.action=='logs':return subprocess.run(['journalctl','--user','-u',a.unit,'-n','60','--no-pager'],check=False).returncode
        else:return ctl(a.action,a.unit,check=False)
    except (OSError,ValueError,subprocess.CalledProcessError) as e:
        print('User service action failed: '+str(e),file=sys.stderr);return 1
    return 0

if __name__=='__main__':raise SystemExit(main())

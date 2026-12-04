# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Quick source-install prerequisites; privileged package changes are opt-in only."""
import argparse
import importlib.util
import platform
import shlex
import shutil
import subprocess
import sys

# Only distribution repositories; no third-party repositories or shell commands.
PACKAGES={
    'apt-get':{'git':'git','venv':'python3-venv','timezone':'tzdata','trust':'ca-certificates'},
    'dnf':{'git':'git','venv':'python3-pip','timezone':'tzdata','trust':'ca-certificates'},
}

def distribution():
    try:value=platform.freedesktop_os_release()
    except OSError:return 'unknown',None
    name=value.get('PRETTY_NAME',value.get('ID','unknown'))
    family={value.get('ID',''),*value.get('ID_LIKE','').split()}
    manager='apt-get' if family&{'debian','ubuntu'} else 'dnf' if family&{'fedora','rhel','centos'} else None
    return name,manager

def inspect():
    missing=[];blocked=[]
    if platform.system()!='Linux' or platform.machine() not in ('x86_64','amd64'):blocked.append('Only Linux x86_64 is qualified for this dependency bundle; ARM64 remains pending.')
    if platform.python_implementation()!='CPython' or not (3,11)<=sys.version_info[:2]<=(3,14):blocked.append('Select an installed CPython 3.11–3.14 using OPENSEESTAR_PYTHON=/path/to/python; system Python will not be replaced.')
    libc,version=platform.libc_ver()
    try:compatible=libc=='glibc' and tuple(map(int,version.split('.')[:2]))>=(2,34)
    except ValueError:compatible=False
    if not compatible:blocked.append('glibc >=2.34 is required. Use a compatible distribution; setup will not upgrade libc.')
    if not shutil.which('git'):missing.append(('git','Git is missing'))
    if not all(importlib.util.find_spec(name) for name in ('venv','ensurepip')):missing.append(('venv','Python virtual-environment/pip bootstrap support is missing'))
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo('America/Regina');ZoneInfo('America/New_York')
    except (ImportError,KeyError,ValueError):missing.append(('timezone','IANA timezone data is missing'))
    try:
        import ssl
        if not ssl.create_default_context().get_ca_certs():missing.append(('trust','System CA certificates are missing'))
    except (ImportError,OSError):blocked.append('Selected Python needs working SSL support; choose a complete distribution Python.')
    try:
        import sqlite3
        with sqlite3.connect(':memory:') as db:db.execute("CREATE VIRTUAL TABLE test USING fts5(value, tokenize='trigram')")
    except Exception:
        # SQLite is part of the selected interpreter: installing a CLI is not a fix.
        blocked.append('Selected Python lacks SQLite FTS5/trigram support; use a compatible distribution Python.')
    return missing,blocked

def install_commands(manager,missing):
    if manager not in PACKAGES:return []
    packages=sorted({PACKAGES[manager][kind] for kind,_ in missing})
    if not packages:return []
    return ([['sudo','apt-get','update']] if manager=='apt-get' else [])+[['sudo',manager,'install',*packages]]

def ensure(*,offer=False,probe=inspect,prompt=input,run=subprocess.run):
    name,manager=distribution();missing,blocked=probe()
    print('Prerequisite check:',name,'·',platform.machine(),'· Python',platform.python_version())
    for _,message in missing:print('Missing:',message)
    for message in blocked:print('Cannot continue:',message)
    commands=install_commands(manager,missing)
    if commands:
        print('Suggested system package commands (sudo may ask for your Linux password):')
        for command in commands:print('  '+shlex.join(command))
        print('Python application libraries will still be installed only into OpenSeestar’s isolated environment.')
    elif missing:print('No automatic package recipe for this distribution. Ask its administrator/package manager for Git, venv/ensurepip, tzdata and CA certificates, then re-run this check.')
    if blocked:return False
    if not missing:print('Prerequisites passed. No system packages need installation.');return True
    if not offer or not commands:return False
    if not shutil.which(manager) or not shutil.which('sudo'):
        print('Package manager or sudo unavailable. Have an administrator run the commands above; then retry.');return False
    if prompt('Run exactly these system package commands now? [y/N] ').strip().lower() not in ('y','yes'):
        print('No system changes made. Run the commands yourself when ready.');return False
    try:
        for command in commands:run(command,check=True)
    except (OSError,subprocess.CalledProcessError):
        print('System package installation did not complete. Review the package-manager output and re-run the check; setup has not started.');return False
    remaining,blocked=probe()
    if remaining or blocked:
        print('Prerequisites still need attention. For a non-default Python, install its matching venv package or choose the distribution interpreter.')
        for _,message in remaining:print('Missing:',message)
        for message in blocked:print('Cannot continue:',message)
        return False
    print('System prerequisites rechecked successfully.');return True

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offer-install',action='store_true',help='Show missing packages and offer an explicitly confirmed sudo install')
    args=parser.parse_args(argv)
    return 0 if ensure(offer=args.offer_install) else 1

if __name__=='__main__':raise SystemExit(main())

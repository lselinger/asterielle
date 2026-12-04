# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in Linux installation and lifecycle using the normal Asterielle backend."""
import argparse
from contextlib import contextmanager
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import platform
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import time
import uuid

from .storage import Paths, absolute, xdg
ROOT=Path(__file__).resolve().parent.parent
_CHILDREN={}

def private_json(path,value,*,replace=False):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    temporary=path.with_name('.'+path.name+'-'+uuid.uuid4().hex)
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'w') as f:json.dump(value,f,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
        if replace:os.replace(temporary,path)
        else:os.link(temporary,path)
    finally:temporary.unlink(missing_ok=True)

def read_json(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'r') as f:
        info=os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_size>32768:raise ValueError('Unsafe private profile')
        return json.load(f)

def load(path):
    value=read_json(path)
    if set(value)!={'version','root','python','config','hostnames','unit','id'} or value['version']!=1:raise ValueError('Unsupported installation profile')
    for name in ('root','python','config'):absolute(value[name])
    if not (Path(value['root'])/'asterielle/server.py').is_file():raise ValueError('Installation source is unavailable')
    from .user_service import quote
    quote(value['unit'])
    if not value['unit'].endswith('.service') or '/' in value['unit']:raise ValueError('Invalid unit name')
    return value

def environment(profile):
    paths=Paths.read(profile['config']);temp=paths.cache/'tmp';temp.mkdir(parents=True,exist_ok=True,mode=0o700)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',TMPDIR=str(temp))
    # An ambient developer Python path must not override the managed source.
    env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    return env

def command(profile):
    return [profile['python'],'-B','-m','asterielle.server','--config-dir',profile['config'],
            '--security-dir',str(Paths.read(profile['config']).security),*[v for n in profile['hostnames'] for v in ('--hostname',n)]]

@contextmanager
def stopped(profile):
    """The existing cross-process lock also recognizes portable launches."""
    from .instance_lock import single_instance
    with single_instance(profile['config']):yield

def process_identity(pid):
    # starttime prevents PID reuse; cmdline prevents signalling an unrelated process.
    p=Path('/proc')/str(pid)
    try:
        raw=(p/'stat').read_text();fields=raw[raw.rindex(')')+2:].split()
        if fields[0]=='Z':return None
        return {'start':fields[19],'command':(p/'cmdline').read_bytes().hex()}
    except (FileNotFoundError,ProcessLookupError):return None

def receipt_path(profile):return Path(profile['config'])/'appliance-process.json'

def running(profile):
    try:r=read_json(receipt_path(profile))
    except FileNotFoundError:return None
    if type(r.get('pid')) is int and r['pid']>0 and r.get('identity') is not None and process_identity(r['pid'])==r['identity']:return r['pid']
    return None

def log_path(profile):return Paths.read(profile['config']).logs/'backend.log'

def tls_probe(store,identifier,names,*,public=False):
    """A real local TLS handshake validates chains, keys, usages and hostname policy."""
    import threading
    context=store.tls_context(identifier,names)
    if public:client=ssl.create_default_context()
    else:
        ca=store.public_ca(identifier)
        client=ssl.create_default_context(cadata=ca.decode('ascii') if isinstance(ca,bytes) else ca)
    errors=[]
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen();listener.settimeout(5)
        def serve():
            try:
                peer,_=listener.accept()
                with peer:
                    with context.wrap_socket(peer,server_side=True) as stream:stream.recv(1)
            except Exception as e:errors.append(e)
        thread=threading.Thread(target=serve,daemon=True);thread.start()
        try:
            for name in names:
                # One listener per validated name is needed for more than one handshake.
                if name!=names[0]:tls_probe(store,identifier,[name],public=public);continue
                with socket.create_connection(listener.getsockname(),timeout=5) as raw:
                    with client.wrap_socket(raw,server_hostname=name) as stream:stream.sendall(b'.')
        finally:thread.join(6)
        if errors:raise ValueError('Certificate TLS handshake failed')

def pem_file(path,*,key=False):
    fd=os.open(Path(path).expanduser(),os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        info=os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>65536 or key and (info.st_uid!=os.getuid() or info.st_mode&0o077):raise ValueError('Use a bounded regular PEM file; private keys must be owner-only (0600)')
        return f.read(65537).decode('ascii')

def provision(profile,kind,names,certificate=None,key=None):
    from .https_certificates import CertificateStore
    from .settings import SettingsStore
    paths=Paths.read(profile['config']);store=CertificateStore(paths.config,root=paths.security)
    with stopped(profile):
        if kind=='generate':result=store.generate(names)
        else:result=store.import_server(pem_file(certificate),pem_file(key,key=True),names,require_complete=True)
        tls_probe(store,result['id'],names,public=kind=='public')
        settings=SettingsStore(paths.config);value,_=settings.read();value['listener'].update(protocol='https',certificate_id=result['id'],http_acknowledged=False)
        settings.save(value)
    return result

def question(prompt):
    if sys.stdin.isatty():return input(prompt)
    # Do not buffer answers intended for the post-bootstrap isolated interpreter.
    print(prompt,end='',flush=True);line=bytearray()
    while True:
        byte=os.read(sys.stdin.fileno(),1)
        if not byte:
            if not line:raise EOFError('No answer supplied; setup preserved its current state')
            break
        if byte==b'\n':break
        line.extend(byte)
    return line.decode('utf-8')

def ask(prompt,default):return question(f'{prompt} [{default}]: ').strip() or str(default)
def yes(prompt):return question(prompt+' [y/N] ').strip().lower() in ('y','yes')

def bootstrap(target,mode,wheelhouse=None):
    spec=importlib.util.spec_from_file_location('oss_bootstrap',ROOT/'scripts/bootstrap.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.bootstrap(mode=mode,target=target,appliance=True,wheelhouse=wheelhouse)

def setup(args):
    profile_path=args.profile
    if profile_path.exists():
        profile=load(profile_path);validate(profile)
        print('Existing installation preserved. Use start, configure-tls or update; setup does not overwrite it.');return
    print('Asterielle · optional dedicated Linux installation')
    print('Platform:',platform.system(),platform.machine(),platform.libc_ver(),'Python',platform.python_version())
    try:print('Distribution:',platform.freedesktop_os_release().get('PRETTY_NAME','unknown'))
    except OSError:pass
    print('Requires CPython 3.11–3.14, venv/ensurepip, glibc >=2.34, SQLite FTS5 and timezone data. No system packages are installed automatically.')
    defaults=Paths.defaults()
    values={}
    for name in ('config','data','images','cache','logs','security'):
        default=values['data']/('captures' if name=='images' else 'https') if name in ('images','security') else getattr(defaults,name)
        values[name]=absolute(ask(name.capitalize()+' directory',default))
    paths=Paths(**values)
    paths.check_existing()
    # Refuse adopting a pre-existing settings installation implicitly.
    if (paths.config/'config.json').exists():raise ValueError('Existing settings found. Preserve them; select a new configuration directory or use the portable launcher with --config-dir.')
    runtime=absolute(ask('Isolated Python environment',paths.data/'runtime'))
    print('Dependencies use exact existing pins and SHA-256-checked binary wheels. No system Python changes.')
    bootstrap(runtime,args.mode,args.wheelhouse)
    paths.prepare()
    profile={'version':1,'root':str(ROOT),'python':str(runtime/'bin/python'),'config':str(paths.config),'hostnames':[],'unit':'asterielle.service','id':uuid.uuid4().hex}
    private_json(profile_path,profile)
    # TLS operations run inside the isolated runtime rather than system Python.
    result=subprocess.run([profile['python'],'-B','-m','asterielle.appliance','finish-setup','--profile',str(profile_path)],cwd=ROOT,env=environment(profile))
    if result.returncode:raise ValueError('Setup paused; profile and dependencies preserved. Resume with appliance.sh finish-setup.')

def configure_network(args,profile):
    from .listener import interfaces, validate_listener
    from .settings import SettingsStore
    headless=yes('Headless/LAN server installation? (No = local desktop)')
    available=interfaces();print('Local IPv4 addresses:',', '.join(a['address'] for a in available))
    address=ask('Listen on numeric IPv4',next((a['address'] for a in available if a['address']!='127.0.0.1'),'127.0.0.1') if headless else '127.0.0.1')
    if address not in {a['address'] for a in available}|{'127.0.0.1'}:raise ValueError('Choose an address actually assigned to this host; no wildcard/public listener is configured')
    import ipaddress
    if address!='127.0.0.1' and not ipaddress.ip_address(address).is_private:raise ValueError('Use a private LAN/VPN interface, not a public internet address')
    port=int(ask('TCP port',8765))
    with stopped(profile):
        settings=SettingsStore(profile['config']);value,_=settings.read()
        value['listener']=validate_listener(dict(mode='loopback' if address=='127.0.0.1' else 'interface',address=address,port=port,all_confirmed=False,protocol='http' if address=='127.0.0.1' else 'https',http_acknowledged=False,certificate_id=None))
        settings.save(value)
    if address!='127.0.0.1' or yes('Configure HTTPS for localhost too?'):
        configure_tls(args,profile)

def finish_setup(args,profile):
    from .settings import SettingsStore
    value,status=SettingsStore(profile['config']).read()
    listener=value['listener']
    configured=status=='configured' and (listener['protocol']=='http' and listener['mode']=='loopback' or listener['protocol']=='https' and listener['certificate_id'] is not None)
    if configured:
        print(f"Saved network: {listener['protocol']}://{listener['address']}:{listener['port']}")
        keep=ask('Keep saved network and certificate configuration?', 'Y').lower() in ('y','yes')
    else:keep=False
    if not keep:configure_network(args,profile)
    validate(profile)
    unit=unit_path(profile)
    ours=managed_unit(profile,args.profile)
    if unit.exists() or unit.is_symlink():
        if ours:print('This installation’s user service is already installed; preserved.')
        else:
            print('Existing service belongs to another launch configuration; preserved:',unit)
            print('Continuing without installing a second service. Your existing launcher still works; this profile can be started separately when its port is free.')
    elif yes('Install optional systemd user service? (does not start or enable it)'):
        service(profile,args.profile,'install');ours=True
        if yes('Enable automatic startup at login?'):
            service(profile,args.profile,'enable')
            if yes('Also request startup at boot, before login?'):
                linger=subprocess.run(['loginctl','show-user',str(os.getuid()),'-p','Linger','--value'],capture_output=True,text=True)
                print('Boot prerequisite verified: lingering is enabled.' if linger.returncode==0 and linger.stdout.strip()=='yes' else 'Boot startup is NOT ready: user lingering is not enabled. Ask your administrator to enable it; setup does not change system configuration.')
            print('Startup before login requires user lingering. Check: loginctl show-user "$USER" -p Linger. Ask your administrator to enable it if required; setup does not alter system configuration.')
    # Never replace or stop an application already using the requested endpoint.
    listener=SettingsStore(profile['config']).read()[0]['listener']
    try:
        with socket.socket() as probe:probe.bind((listener['address'],listener['port']))
    except OSError as error:
        import errno
        if error.errno!=errno.EADDRINUSE:raise
        print('Setup saved successfully. The selected port is already in use; no additional backend was started or existing process stopped.')
        print('Keep using the running app. Start this profile only after deliberately stopping the other launch configuration, or explicitly choose a different port.')
        return
    if yes('Start Asterielle now?'):
        if ours:
            if service(profile,args.profile,'start'):raise ValueError('User service did not start')
            wait_ready(profile)
        else:start(profile)
    print('Setup complete. LAN access remains authenticated; the access code changes on restart and is available only in the private log/journal. Browser trust must be verified on each client.')

def configure_tls(args,profile):
    from .https_certificates import identities
    from .settings import SettingsStore
    settings,_=SettingsStore(profile['config']).read();listener=settings['listener']
    print('HTTPS: 1 private Observatory CA; 2 import private certificate/full chain + key; 3 existing publicly trusted hostname certificate/full chain + key')
    kind={'1':'generate','2':'import','3':'public'}[ask('Certificate option',1)]
    names=identities([n.strip() for n in ask('Certificate DNS names/IP SANs (comma separated)',listener['address']).split(',')])
    if kind=='public' and all(n.replace('.','').isdigit() for n in names):raise ValueError('Public certificate option requires your DNS hostname')
    certificate=key=None
    if kind!='generate':
        certificate=ask('PEM certificate chain file (leaf first, intermediates; private root last)','')
        key=ask('Owner-only PEM private key file','')
    result=provision(profile,kind,names,certificate,key)
    # DNS-only certificates must not advertise an IP URL they do not cover.
    profile['hostnames']=[n for n in names if not n.replace('.','').isdigit()]
    private_json(args.profile,profile,replace=True)
    print('Certificate validated with a real TLS handshake. Expiry:',result.get('not_after',result.get('expires_at','see certificate status')))
    if result['ca_available']:print('Export ONLY the public CA: sh scripts/appliance.sh export-ca --output /path/to/observatory-ca.crt')
    print('No client trust was installed. Follow docs/installation.md before opening a LAN browser.')

def validate(profile):
    spec=importlib.util.spec_from_file_location('oss_bootstrap',ROOT/'scripts/bootstrap.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module.verify_environment(Path(profile['python']),Path(profile['root']),True)
    paths=Paths.read(profile['config'])
    if not paths.config.is_dir():raise ValueError('Configuration directory unavailable')
    # Probe write access without touching user data.
    for folder in set(paths.__dict__.values()):
        marker=folder/('.install-check-'+uuid.uuid4().hex)
        fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd);marker.unlink()
    print('Runtime and selected storage verified. No telescope connection was made.')

def start(profile):
    if running(profile):raise ValueError('Managed backend already running')
    with stopped(profile):pass
    from .settings import SettingsStore
    listener=SettingsStore(profile['config']).read()[0]['listener']
    with socket.socket() as probe:probe.bind((listener['address'],listener['port']))
    paths=Paths.read(profile['config']);fd=os.open(log_path(profile),os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600)
    info=os.fstat(fd)
    if info.st_uid!=os.getuid() or info.st_mode&0o077:os.close(fd);raise ValueError('Backend log must be private (0600)')
    with os.fdopen(fd,'ab',buffering=0) as log:
        proc=subprocess.Popen(command(profile),cwd=profile['root'],env=environment(profile),stdout=log,stderr=log,start_new_session=True)
    _CHILDREN[proc.pid]=proc
    identity=process_identity(proc.pid);private_json(receipt_path(profile),{'pid':proc.pid,'identity':identity},replace=True)
    try:
        wait_ready(profile,proc)
    except Exception:
        if proc.poll() is None and process_identity(proc.pid)==identity:proc.send_signal(signal.SIGINT);proc.wait(timeout=10)
        raise
    print('Running; private authentication/startup log:',log_path(profile))

def wait_ready(profile,proc=None):
    from .settings import SettingsStore
    from .https_certificates import CertificateStore
    listener=SettingsStore(profile['config']).read()[0]['listener'];host=listener['address'];names=profile['hostnames'] or [host]
    context=None
    if listener['protocol']=='https':
        store=CertificateStore(profile['config'],root=Paths.read(profile['config']).security)
        desc=store.describe(listener['certificate_id'],required=names)
        if not desc['valid']:raise ValueError('Certificate invalid for configured endpoints')
        context=ssl.create_default_context()
        if desc['ca_available']:
            ca=store.public_ca(listener['certificate_id']);context.load_verify_locations(cadata=ca.decode() if isinstance(ca,bytes) else ca)
    for _ in range(100):
        if proc and proc.poll() is not None:raise ValueError('Backend failed to start; inspect the private log (it may contain the access code)')
        try:
            with socket.create_connection((host,listener['port']),timeout=.3) as raw:
                stream=context.wrap_socket(raw,server_hostname=names[0]) if context else raw
                with stream:
                    stream.sendall(f"GET / HTTP/1.1\r\nHost: {names[0]}:{listener['port']}\r\nConnection: close\r\n\r\n".encode())
                    response=stream.recv(1024)
                    if not response.startswith((b'HTTP/1.0 200',b'HTTP/1.1 200')):raise ValueError('Unexpected application response')
            break
        except (ConnectionError,TimeoutError,OSError):time.sleep(.1)
    else:raise ValueError('Listener did not become ready')
    # Only show DNS URLs when they resolve to the actual selected interface.
    for name in names:
        try:addresses={a[4][0] for a in socket.getaddrinfo(name,None,socket.AF_INET)}
        except socket.gaierror:addresses=set()
        if host in addresses:print(f"Verified listener: {listener['protocol']}://{name}:{listener['port']}")
        else:print('TLS/listener verified locally; DNS must resolve',name,'to',host,'before its URL is usable.')

def stop(profile):
    pid=running(profile)
    if not pid:
        with stopped(profile):pass
        print('Managed backend stopped.');return
    os.kill(pid,signal.SIGINT)
    for _ in range(300):
        if running(profile) is None:
            child=_CHILDREN.pop(pid,None)
            if child is not None:child.wait(timeout=2)
            print('Backend stopped gracefully.');return
        time.sleep(.1)
    raise ValueError('Backend still stopping; no SIGKILL or automatic retry was sent')

def managed_unit(profile,path):
    from .user_service import quote
    unit=unit_path(profile)
    return unit.is_file() and not unit.is_symlink() and unit.read_text().startswith('# Managed by OpenSeestar appliance setup;') and quote(path) in unit.read_text()

def unit_path(profile):return xdg('XDG_CONFIG_HOME','.config').parent/'systemd/user'/profile['unit']

def service(profile,path,action):
    from .user_service import quote
    unit=unit_path(profile)
    if action!='install' and (unit.is_symlink() or not unit.is_file() or not unit.read_text().startswith('# Managed by OpenSeestar appliance setup;') or quote(path) not in unit.read_text()):raise ValueError('Existing service belongs to a different installation; preserved')
    def ctl(*args,check=True):return subprocess.run(['systemctl','--user',*args],check=check).returncode
    if action=='install':
        if unit.exists() or unit.is_symlink():raise ValueError('Existing unit preserved')
        unit.parent.mkdir(parents=True,exist_ok=True)
        from .user_service import unit_text
        text=unit_text(profile['root'],executable=(profile['python'],'-B','-m','asterielle.appliance','foreground','--profile',str(path)),log=log_path(profile))
        text=text.replace('# Managed by OpenSeestar user-service setup;', '# Managed by OpenSeestar appliance setup;')
        with unit.open('x') as f:f.write(text)
        unit.chmod(0o600);ctl('daemon-reload');print('Installed; not started or enabled.')
    elif action=='uninstall':
        if not unit.read_text().startswith('# Managed by OpenSeestar appliance setup;'):raise ValueError('Not this installer’s unit; preserved')
        ctl('stop',profile['unit']);ctl('disable',profile['unit'],check=False);unit.unlink();ctl('daemon-reload')
        print('Service removed; all application, configuration and image files retained.')
    elif action=='logs':return subprocess.run(['journalctl','--user','-u',profile['unit'],'-n','50','--no-pager']).returncode
    else:return ctl(action,profile['unit'],check=False)

def backup(profile,output):
    output=absolute(output)
    roots={name:path for name,path in Paths.read(profile['config']).__dict__.items() if name!='cache'}
    if any(output.is_relative_to(p) for p in roots.values()):raise ValueError('Backup must be outside source directories')
    runtime=Path(profile['python']).parent.parent
    excluded={runtime,runtime.resolve()}
    with stopped(profile):
        fd=os.open(output,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as file,tarfile.open(fileobj=file,mode='w:gz',dereference=False) as archive:
            for name,path in roots.items():
                def safe(info):
                    source=path/Path(info.name).relative_to(name)
                    if source in excluded or name=='config' and source.name in ('backend.lock','appliance-process.json') and source.parent==path:return None
                    marker=source/'.openseestar-runtime.json'
                    if info.isdir() and marker.is_file() and not marker.is_symlink():
                        try:
                            if read_json(marker)=={'version':1,'source':profile['root']}:return None
                        except (ValueError,OSError):pass
                    if not (info.isfile() or info.isdir()):raise ValueError('Backup refuses symlinks/devices; source unchanged')
                    return info
                archive.add(path,arcname=name,filter=safe)
    print('Private backup created. It contains credentials and original images; protect it. Browser-local plans/layouts require separate browser export/backup.')

def clear_cache(profile,apply=False):
    root=Paths.read(profile['config']).cache
    # Never recursively remove an arbitrary configured directory.
    target=root/'tmp'
    others=[p for name,p in Paths.read(profile['config']).__dict__.items() if name!='cache']
    if any(p==target or p.is_relative_to(target) or root.is_relative_to(p) for p in others):raise ValueError('Cache overlaps persistent storage; cleanup refused')
    print('Disposable Asterielle temporary directory:',target)
    print('Config, captures, imported FITS, credentials and source are never removed by cache cleanup.')
    if not apply:return
    import shutil
    with stopped(profile):
        if target.is_symlink():raise ValueError('Symlink cache preserved')
        if input('Type the exact temporary directory to remove: ').strip()!=str(target):raise ValueError('Cancelled')
        if target.exists():shutil.rmtree(target)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('setup','finish-setup','configure-tls','validate','foreground','start','stop','restart','status','logs','install-service','remove-service','enable','disable','backup','clear-cache','export-ca','update','uninstall'))
    p.add_argument('--profile',type=Path,default=xdg('XDG_CONFIG_HOME','.config')/'installation.json')
    p.add_argument('--mode',choices=('online','offline'),default='online');p.add_argument('--wheelhouse',type=Path)
    p.add_argument('--output',type=Path);p.add_argument('--apply',action='store_true')
    args=p.parse_args(argv);args.profile=absolute(args.profile)
    try:
        if args.action=='setup':setup(args);return 0
        profile=load(args.profile)
        # Re-execute with the exact isolated interpreter for crypto/dependency operations.
        if Path(sys.executable).absolute()!=Path(profile['python']).absolute():
            os.execve(profile['python'],[profile['python'],'-B','-m','asterielle.appliance',*(sys.argv[1:] if argv is None else argv)],environment(profile))
        action=args.action
        if action=='foreground':os.chdir(profile['root']);os.execve(profile['python'],command(profile),environment(profile))
        elif action=='finish-setup':finish_setup(args,profile)
        elif action=='configure-tls':configure_tls(args,profile)
        elif action=='validate':validate(profile)
        elif action in ('install-service','remove-service','enable','disable'):return service(profile,args.profile,{'install-service':'install','remove-service':'uninstall'}.get(action,action)) or 0
        elif action in ('start','stop','restart'):
            if managed_unit(profile,args.profile):return service(profile,args.profile,action) or 0
            if action in ('stop','restart'):stop(profile)
            if action in ('start','restart'):start(profile)
        elif action=='status':
            if managed_unit(profile,args.profile):return service(profile,args.profile,'status') or 0
            print('Managed PID:',running(profile) or 'stopped')
        elif action=='logs':print('Private log (may contain access code):',log_path(profile))
        elif action=='backup':
            if not args.output:raise ValueError('--output /absolute/private-backup.tar.gz required')
            backup(profile,args.output)
        elif action=='clear-cache':clear_cache(profile,args.apply)
        elif action=='export-ca':
            from .https_certificates import CertificateStore
            from .settings import SettingsStore
            if not args.output:raise ValueError('--output required; only the public CA will be exported')
            store=CertificateStore(profile['config'],root=Paths.read(profile['config']).security)
            data=store.public_ca(SettingsStore(profile['config']).read()[0]['listener']['certificate_id'])
            fd=os.open(absolute(args.output),os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'wb') as f:f.write(data if isinstance(data,bytes) else data.encode())
            import hashlib
            print('Exported public CA only. SHA-256 file fingerprint:',hashlib.sha256(data if isinstance(data,bytes) else data.encode()).hexdigest())
        elif action=='update':
            with stopped(profile):
                if subprocess.check_output(['git','status','--porcelain'],cwd=profile['root']).strip():raise ValueError('Working tree has changes; update preserved it. Review/commit before updating.')
                print('Updates require an explicit git pull --ff-only from your chosen trusted remote; this command never changes remotes or fetches automatically.')
                if managed_unit(profile,args.profile):raise ValueError('Remove the stopped service before switching runtime, then reinstall it. Current service/profile preserved.')
                target=Paths.read(profile['config']).data/('runtime-'+uuid.uuid4().hex[:12])
                bootstrap(target,args.mode,args.wheelhouse);profile['python']=str(target/'bin/python');private_json(args.profile,profile,replace=True)
                print('Verified dependencies switched; prior environment retained. Reinstall the stopped user unit if its interpreter changed.')
        elif action=='uninstall':
            print('Removal inventory: service unit',unit_path(profile),'and private profile',args.profile)
            print('Source, runtime, configuration, credentials, all data and images are retained. Back up before any manual directory removal.')
            if args.apply:
                with stopped(profile):
                    if input('Type REMOVE SERVICE AND PROFILE to proceed: ')!='REMOVE SERVICE AND PROFILE':raise ValueError('Cancelled')
                    if managed_unit(profile,args.profile):raise ValueError('Run remove-service first, then uninstall')
                    args.profile.unlink()
    except (ValueError,OSError,RuntimeError,KeyError,EOFError,subprocess.SubprocessError,ssl.SSLError) as e:
        print('Asterielle setup/action stopped: '+str(e),file=sys.stderr);return 1
    return 0

if __name__=='__main__':raise SystemExit(main())

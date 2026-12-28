#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a portable archive from a Git revision and reviewed local inputs."""
import argparse
import csv
import fnmatch
import gzip
from hashlib import file_digest
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
RELEASE_ROOT = 'Asterielle'
PUBLIC_ALPHA_ROOT = '3e390c92612ac460d4b39ca41641ed6787751eaa'
CRYPTO = ('cryptography', 'cffi', 'pycparser')


def git(*args):
    return subprocess.check_output(('git', '-C', ROOT, *args))


def sha(path):
    with path.open('rb') as f:
        return file_digest(f, 'sha256').hexdigest()


def verified(path, digest):
    if not path.is_file() or path.is_symlink() or sha(path) != digest:
        raise ValueError(f'Missing or invalid reviewed input: {path.name}')
    return path


def source_file(revision, name):
    return git('show', f'{revision}:{name}')


def stage_source(revision, stage, machine):
    patterns = [line for line in source_file(revision, 'packaging/portable.allowlist').decode().splitlines()
                if line and not line.startswith('#')]
    paths = git('ls-tree', '-rz', '--name-only', revision).decode().strip('\0').split('\0')
    include = [p for p in patterns if not p.startswith('!')]
    exclude = [p[1:] for p in patterns if p.startswith('!')]
    keep = sorted(path for path in paths if any(fnmatch.fnmatchcase(path, p) for p in include)
                  and not any(fnmatch.fnmatchcase(path, p) for p in exclude))
    if not all(any(fnmatch.fnmatchcase(path, p) for path in keep) for p in include):
        raise ValueError('Portable allowlist contains missing paths')
    with subprocess.Popen(('git', '-C', ROOT, 'archive', revision, '--', *keep),
                          stdout=subprocess.PIPE) as child:
        with tarfile.open(fileobj=child.stdout, mode='r|') as archive:
            archive.extractall(stage, filter='data')
        if child.wait() != 0:
            raise ValueError('Cannot read the selected Git tree')
    launcher = stage / 'packaging/launch'
    (stage / 'launch').write_text(launcher.read_text().replace('@MACHINE@', machine))
    launcher.unlink()
    (stage / 'packaging/PORTABLE-START.md').rename(stage / 'QUICK-START.md')
    (stage / 'packaging').rmdir()
    (stage / 'launch').chmod(0o755)


def select_wheels(index, wheelhouse, machine):
    wheels = {}
    for package in index['packages']:
        def supported(item):
            filename = item['filename']
            return (filename.endswith('-none-any.whl') or
                    filename.endswith(machine + '.whl') and
                    ('-abi3-' in filename or '-cp314-cp314-' in filename))
        matching = [item for item in package['wheels'] if supported(item) and (wheelhouse / item['filename']).exists()]
        if len(matching) != 1:
            raise ValueError(f'Provide exactly one reviewed {machine} wheel for {package["name"]}')
        item = matching[0]
        path = verified(wheelhouse / item['filename'], item['sha256'])
        if path.stat().st_size != item['bytes']:
            raise ValueError(f'Unexpected artifact size: {path.name}')
        wheels[package['name']] = dict(version=package['version'], file=path.name,
                                      sha256=item['sha256'], url=item['url'])
    return wheels


def elf_machine(path):
    with path.open('rb') as stream:
        header = stream.read(20)
    if len(header) < 20 or not header.startswith(b'\x7fELF\x02\x01'):
        raise ValueError('Expected a 64-bit little-endian Linux ELF executable')
    return {62:'x86_64', 183:'aarch64'}.get(int.from_bytes(header[18:20], 'little'))


def stage_public_opencv(revision, stage, site, module, sources, machine):
    spec = json.loads(source_file(revision, 'packaging/public-opencv.json'))
    binary = verified(module, spec['binaries'][machine])
    source = verified(sources, spec['source_sha256'])
    if elf_machine(binary) != machine:
        raise ValueError('OpenCV must target the same architecture as Python')
    dynamic = subprocess.check_output(['readelf', '--dynamic', binary], text=True)
    dependencies = set(re.findall(r'\(NEEDED\)[^\n]*\[([^]]+)\]', dynamic))
    supported = {'libc.so.6', 'libm.so.6', 'libstdc++.so.6', 'libgcc_s.so.1', 'libpthread.so.0',
                 'librt.so.1', 'libdl.so.2', 'libpython3.14.so.1.0'}
    supported.add({'x86_64':'ld-linux-x86-64.so.2', 'aarch64':'ld-linux-aarch64.so.1'}[machine])
    if not dependencies or dependencies - supported or re.search(r'\((?:RUNPATH|RPATH)\)', dynamic):
        raise ValueError('Public OpenCV must use only the supported runtime libraries and no embedded lookup path')
    versions = subprocess.check_output(['readelf', '--version-info', binary], text=True)
    required = spec['required_glibc'][machine]
    if any(tuple(map(int, value.split('.'))) > tuple(map(int, required.split('.')))
           for value in re.findall(r'\bGLIBC_([0-9.]+)\b', versions)):
        raise ValueError(f'Public OpenCV exceeds the glibc {required} baseline')
    shutil.copyfile(binary, site / 'cv2.so')
    notice = stage / 'data/licenses/portable-opencv'
    notice.mkdir()
    license_files = {
        'OpenCV-LICENSE': 'LICENSE',
        'SoftFloat-LICENSE': 'modules/core/3rdparty/SoftFloat/COPYING.txt',
        'flatbuffers-LICENSE': '3rdparty/flatbuffers/LICENSE.txt',
        'dlpack-LICENSE': '3rdparty/dlpack/LICENSE',
        'libjpeg-turbo-LICENSE.md': '3rdparty/libjpeg-turbo/LICENSE.md',
        'libjpeg-turbo-README.ijg': '3rdparty/libjpeg-turbo/README.ijg',
        'libpng-LICENSE': '3rdparty/libpng/LICENSE',
        'zlib-LICENSE': '3rdparty/zlib/LICENSE',
    }
    with tarfile.open(source) as archive:
        for output, name in license_files.items():
            with archive.extractfile(f"opencv-{spec['revision']}/{name}") as body:
                (notice / output).write_bytes(body.read())
        if machine == 'aarch64':
            headers = set()
            prefix = f"opencv-{spec['revision']}/hal/carotene/"
            for member in archive.getmembers():
                if member.isfile() and member.name.startswith(prefix) and member.name.endswith(('.cpp', '.hpp')):
                    with archive.extractfile(member) as body:
                        header = body.read(4096).split(b'*/', 1)[0]
                    if header.startswith(b'/*') and b'Copyright' in header:
                        headers.add(header + b'*/\n')
            if not headers:
                raise ValueError('Expected Carotene attribution in the pinned ARM64 source')
            (notice / 'Carotene-LICENSE.txt').write_bytes(b'\n'.join(sorted(headers)))
    (notice / 'build-alpha-opencv.sh').write_bytes(source_file(revision, 'scripts/build-alpha-opencv.sh'))
    return dict(version=spec['version'], source_revision=spec['revision'],
                source_sha256=spec['source_sha256'], binary_sha256=spec['binaries'][machine],
                required_glibc=spec['required_glibc'][machine])


def prune_unused_utility_links(runtime):
    # The corresponding standalone developer tools are removed above the
    # portable runtime boundary. Python entry points and library links remain.
    for name, target in (('pydoc3', 'pydoc3.14'), ('python3-config', 'python3.14-config')):
        path = runtime / 'bin' / name
        if path.is_symlink() and os.readlink(path) == target and not path.exists():
            path.unlink()


def verify_runtime_links(runtime):
    root = runtime.resolve()
    for path in runtime.rglob('*'):
        if path.is_symlink() and (not path.resolve(strict=True).is_relative_to(root)
                                 or os.path.isabs(os.readlink(path))):
            raise ValueError(f'Unsafe portable runtime link: {path.relative_to(runtime)}')


def stage_runtime(revision, stage, inputs, wheelhouse, pins, scratch, runner, opencv=None):
    python = pins['python_artifact']
    with tarfile.open(verified(inputs / python['file'], python['sha256'])) as archive:
        archive.extractall(stage, filter='data')
    runtime = stage / 'runtime'
    (stage / 'python').rename(runtime)
    machine = pins['machine']
    interpreter = runtime / 'bin/python3.14'
    if elf_machine(interpreter) != machine:
        raise ValueError(f'The bundled Python must target {machine}')
    site = runtime / 'lib/python3.14/site-packages'
    index = json.loads(source_file(revision, f'data/installation/wheels-{machine}.json'))
    if opencv:
        index['packages'] = [package for package in index['packages'] if package['name'] != 'opencv-python-headless']
    wheels = select_wheels(index, wheelhouse, machine)
    zone = pins['timezone']
    verified(inputs / zone['file'], zone['sha256'])
    wheels['tzdata'] = zone
    lock = scratch / 'install.lock'
    lock.write_text(''.join(f"{name}=={a['version']} --hash=sha256:{a['sha256']}\n"
                            for name, a in sorted(wheels.items())))
    env = dict(os.environ, PIP_CONFIG_FILE=os.devnull, LC_ALL='C', TZ='UTC')
    subprocess.run([*runner, interpreter, '-IB', '-m', 'pip', '--isolated',
                    '--disable-pip-version-check', 'install', '--no-index', '--no-compile',
                    '--only-binary=:all:', '--require-hashes', '--target', site,
                    '--find-links', wheelhouse, '--find-links', inputs, '-r', lock],
                   env=env, check=True)
    staged_bin = site / 'bin'
    if staged_bin.exists():
        shutil.rmtree(staged_bin)  # wheel CLI scripts contain the build interpreter path
    # pip's RECORD includes hashes for stripped CLI entry points. Those
    # launchers embed the temporary build prefix, so remove their rows too.
    for record in site.glob('*.dist-info/RECORD'):
        with record.open(newline='') as content:
            entries = [row for row in csv.reader(content)
                       if (site / row[0]).resolve().is_relative_to(site) and (site / row[0]).is_file()]
        with record.open('w', newline='') as content:
            csv.writer(content).writerows(sorted(entries))
    for path in [runtime / 'include', runtime / 'share', runtime / 'lib/pkgconfig',
                 runtime / 'lib/python3.14/test', runtime / 'lib/python3.14/ensurepip',
                 runtime / 'lib/python3.14/idlelib', runtime / 'lib/python3.14/turtledemo',
                 *site.glob('pip*'), *runtime.glob('lib/python3.14/config-*')]:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    for path in runtime.rglob('*'):
        if path.is_file() and (path.suffix in ('.a', '.pyc', '.pyo') or
                               path.parent == runtime / 'bin' and not path.name.startswith('python')):
            path.unlink()
        elif path.is_file() and path.parent == runtime / 'bin' and path.name.endswith('-config'):
            path.unlink()
    prune_unused_utility_links(runtime)
    verify_runtime_links(runtime)
    # Remove compiler output paths in unused build sysconfig metadata. Keep the
    # runtime configuration API but replace these known build-only locations.
    for path in (runtime / 'lib/python3.14').glob('_sysconfigdata_*.py'):
        data = path.read_text()
        for prefix in ('/tools/host', '/build', '/workspace'):
            data = data.replace(prefix, '/usr/local')
        path.write_text(data)
    crypto = {}
    for dist in metadata.distributions(path=[str(site)]):
        name = dist.metadata['Name'].lower()
        if name not in CRYPTO:
            continue
        crypto[name] = {str(path): sha(site / path) for path in dist.files
                        if not str(path).endswith('.dist-info/RECORD')}
    if set(crypto) != set(CRYPTO):
        raise ValueError('Incomplete staged cryptography closure')
    return wheels, crypto


def stage_smart_runtime(revision, stage, inputs, scratch, machine, compiler, runner, glibc):
    spec = json.loads(source_file(revision, 'packaging/smart-runtime.json'))
    archive = verified(inputs / spec['source'], spec['source_sha256'])
    with tarfile.open(archive) as source:
        source.extractall(scratch, filter='data')
    engine = scratch / ('quickjs-' + spec['version'])
    adapter = scratch / 'smart-runtime.c'
    adapter.write_bytes(source_file(revision, 'scripts/smart-runtime.c'))
    worker = stage / 'runtime/bin/asterielle-smart'
    parts = ('quickjs', 'dtoa', 'libregexp', 'libunicode', 'cutils')
    subprocess.run([compiler, '-std=gnu11', '-D_GNU_SOURCE', '-DNDEBUG',
                    f'-DCONFIG_VERSION="{spec["version"]}"', '-O2', '-g0',
                    '-I', engine, adapter, *(engine / (part + '.c') for part in parts),
                    '-Wl,--build-id=none,-s', '-lm', '-pthread', '-o', worker],
                   check=True, timeout=180)
    if elf_machine(worker) != machine:
        raise ValueError(f'The bundled SMART worker must target {machine}')
    headers = subprocess.check_output(['readelf', '-d', '-V', worker], text=True)
    needed = set(re.findall(r'\(NEEDED\).*?\[([^]]+)\]', headers))
    loader = {'aarch64':'ld-linux-aarch64.so.1', 'x86_64':'ld-linux-x86-64.so.2'}[machine]
    if not needed or needed - {'libc.so.6', 'libm.so.6', 'libpthread.so.0', 'libgcc_s.so.1', loader}:
        raise ValueError(f'Unexpected SMART runtime dependencies: {sorted(needed)}')
    ceiling = tuple(map(int, glibc.split('.')))
    if any(tuple(map(int, version.split('.'))) > ceiling for version in
           re.findall(r'\bGLIBC_([0-9.]+)\b', headers)):
        raise ValueError(f'Use a C compiler/sysroot targeting glibc {glibc} or earlier for the SMART worker')
    result = subprocess.run([*runner, worker], input=b'JSON.stringify([1+1, typeof require])',
                            capture_output=True, check=True, timeout=20)
    if json.loads(result.stdout) != [2, 'undefined']:
        raise ValueError('The bundled SMART worker did not pass its target smoke test')
    notices = stage / 'data/licenses/portable-smart'
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(engine / 'LICENSE', notices / 'QuickJS-LICENSE.txt')
    (notices / 'source.json').write_text(json.dumps(spec, sort_keys=True, indent=2)+'\n')
    return dict(**spec, binary_sha256=sha(worker), needed=sorted(needed))


def stage_pointing_support(revision, stage, inputs, wheelhouse, index_dir, machine):
    """Stage the pinned engine and source. Include indexes only in a local build."""
    pins = json.loads(source_file(revision, 'data/installation/pointing-support.json'))

    def artifact(root, pin):
        path = verified(root / pin['file'], pin['sha256'])
        if path.stat().st_size != pin['bytes']:
            raise ValueError(f'Unexpected pointing-support artifact size: {path.name}')
        return path

    wheel = artifact(wheelhouse, pins['wheels'][machine])
    source = artifact(inputs, pins['source'])
    indexes = [artifact(index_dir, pin) for pin in pins['indexes']] if index_dir is not None else []
    site = stage / 'runtime/lib/python3.14/site-packages'
    package = 'astrometry_net_engine'
    dist_info = f"{package}-{pins['version']}.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        # The pinned wheel contains only the Python package and wheel metadata.
        if any(name.split('/')[0] not in {package, dist_info} for name in archive.namelist()):
            raise ValueError('Unexpected files in the offline pointing wheel')
        for top in (package, dist_info):
            if (site / top).exists():
                raise ValueError('Start with a runtime without an existing pointing engine')
        archive.extractall(site)
    if elf_machine(site / package / '_an_engine.abi3.so') != machine:
        raise ValueError(f'The offline pointing engine must target {machine}')
    if indexes:
        data = stage / 'data/pointing-index'
        data.mkdir()
        for path in indexes:
            shutil.copyfile(path, data / path.name)
    notices = stage / 'data/licenses/portable-pointing'
    notices.mkdir(parents=True)
    shutil.copyfile(source, notices / source.name)
    return dict(version=pins['version'], wheel=pins['wheels'][machine],
                source=pins['source'], indexes=pins['indexes'],
                index_delivery='bundled-local' if indexes else 'observer-supplied')


def write_archive(stage, archive, timestamp):
    def normalize(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        info.mtime = timestamp
        info.mode = 0o755 if info.isdir() or info.mode & stat.S_IXUSR else 0o644
        info.pax_headers = {}
        return info

    with archive.open('xb') as output, gzip.GzipFile(filename='', fileobj=output, mode='wb', mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode='w') as tar:
            tar.add(stage, arcname=RELEASE_ROOT, filter=normalize)


def build(args):
    revision = git('rev-parse', '--verify', f'{args.revision}^{{commit}}').decode().strip()
    if args.public_version:
        if args.pointing_indexes is not None:
            raise ValueError('Public bundles cannot include the pointing indexes. Use --pointing-engine for observer-supplied indexes.')
        if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+-alpha\.[0-9]+(?:\.[0-9]+){0,2}', args.public_version):
            raise ValueError('Use an explicit Alpha release version')
        # Build public artifacts only from the clean release repository tree.
        roots = git('rev-list', '--max-parents=0', revision).decode().splitlines()
        if roots not in ([revision], [PUBLIC_ALPHA_ROOT]):
            raise ValueError('Build public bundles from an audited source export or the published Alpha lineage')
        if args.opencv is None or args.opencv_source is None:
            raise ValueError('Public Alpha requires the audited still-image OpenCV build and its corresponding source')
    elif args.opencv is not None or args.opencv_source is not None:
        raise ValueError('The reviewed OpenCV inputs are for public bundles')
    timestamp = int(git('show', '-s', '--format=%ct', revision))
    pins = json.loads(source_file(revision, f'packaging/linux-{args.arch}.json'))
    if pins['machine'] != args.arch or (not args.runner and platform.machine() != args.arch):
        raise ValueError('Build on the target architecture or supply a matching userspace emulator')
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = args.output.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Use a private owner-only output directory')
    with tempfile.TemporaryDirectory(prefix='.build-', dir=args.output) as directory:
        scratch = Path(directory)
        stage = scratch / RELEASE_ROOT
        stage.mkdir()
        stage_source(revision, stage, pins['machine'])
        if args.public_version:
            # The public template has links relative to the archive root.
            (stage / 'QUICK-START.md').write_bytes(source_file(revision, 'packaging/PUBLIC-START.md'))
        wheels, crypto = stage_runtime(revision, stage, args.inputs, args.wheels, pins, scratch, args.runner, args.opencv)
        release = dict(schema=1, release=revision[:12], **pins, wheels=wheels, crypto_files=crypto)
        if args.public_version:
            opencv = stage_public_opencv(revision, stage, stage/'runtime/lib/python3.14/site-packages',
                                         args.opencv, args.opencv_source, args.arch)
            release.update(version=args.public_version, application_license='GPL-3.0-or-later',
                           required_glibc=opencv['required_glibc'], opencv=opencv)
        release['smart_runtime'] = stage_smart_runtime(
            revision, stage, args.inputs, scratch, args.arch, args.smart_cc, args.runner,
            release.get('required_glibc', '2.34'))
        if args.pointing_engine or args.pointing_indexes is not None:
            release['pointing_support'] = stage_pointing_support(
                revision, stage, args.inputs, args.wheels, args.pointing_indexes, args.arch)
        (stage / 'portable-release.json').write_text(json.dumps(release, sort_keys=True, indent=2)+'\n')
        prefix = args.public_version or f'private-{revision[:12]}'
        archive = args.output / f'asterielle-{prefix}-linux-{args.arch}.tar.gz'
        write_archive(stage, archive, timestamp)
        if args.public_version:
            # A cross-build cannot qualify delivery through the target OS.
            # A release requires both native receipts, checked together.
            if platform.machine() == args.arch:
                gate = ROOT / 'scripts/qualify_portable.py'
                if gate.read_bytes() != source_file(revision, 'scripts/qualify_portable.py'):
                    raise ValueError('Use the transport check from the signed release revision')
                subprocess.run([sys.executable, '-I', gate, 'run', args.output,
                                revision, args.public_version], check=True)
            else:
                print(f'PENDING native {args.arch} transport qualification', flush=True)
            print('Before release run scripts/qualify_portable.py pair with both native receipts.', flush=True)
        with archive.with_suffix('.gz.sha256').open('x') as sums:
            sums.write(f'{sha(archive)}  {archive.name}\n')
        extracted = sum(path.stat().st_size for path in stage.rglob('*')
                        if path.is_file() and not path.is_symlink())
        print(f'{archive.name}: {archive.stat().st_size:,} compressed bytes, {extracted:,} extracted file bytes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--arch', choices=('x86_64', 'aarch64'), default='x86_64')
    parser.add_argument('--runner', action='append', default=[],
                        help='Optional build-time emulator prefix, one argument per use')
    parser.add_argument('--smart-cc', default='cc', help='C compiler targeting the bundle architecture and glibc baseline')
    pointing = parser.add_mutually_exclusive_group()
    pointing.add_argument('--pointing-engine', action='store_true',
                          help='Bundle the pinned offline engine and source for use with observer-supplied indexes')
    pointing.add_argument('--pointing-indexes', type=lambda path: Path(path).expanduser().resolve(),
                          help='Bundle the pinned engine, source and indexes for private local use')
    parser.add_argument('--public-version', help='Build from the audited public Alpha tree')
    parser.add_argument('--opencv',type=lambda path:Path(path).expanduser().resolve())
    parser.add_argument('--opencv-source',type=lambda path:Path(path).expanduser().resolve())
    for option in ('inputs', 'wheels', 'output'):
        parser.add_argument('--'+option, type=lambda path: Path(path).expanduser().resolve(), required=True)
    os.umask(0o077)
    try:
        build(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as error:
        parser.exit(1, f'Portable build failed: {error}\n')


if __name__ == '__main__':
    main()

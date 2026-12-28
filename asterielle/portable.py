# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline launcher and verification for the private portable distribution."""
import argparse
from hashlib import file_digest
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import signal
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = 'portable-release.json'


def manifest(root):
    value = json.loads((root / MANIFEST).read_text())
    if value['schema'] != 1:
        raise ValueError('Unsupported portable release manifest')
    return value


def packaged_crypto(root, release=None):
    """Verify installed crypto files from the build's reviewed wheel closure."""
    if release is None:
        release = manifest(root)
    site = root / 'runtime/lib/python3.14/site-packages'
    if Path(sys.prefix).resolve() != (root / 'runtime').resolve():
        raise ValueError('Launch with the bundled Python interpreter')
    packages = release['crypto_files']
    if set(packages) != {'cffi', 'cryptography', 'pycparser'}:
        raise ValueError('Incomplete packaged cryptography closure')
    for name, files in packages.items():
        distribution = metadata.distribution(name)
        if distribution.version != release['wheels'][name]['version'] or not files:
            raise ValueError('Packaged cryptography version mismatch')
        recorded = {str(path) for path in distribution.files or ()}
        if {path for path in recorded if not path.endswith('.dist-info/RECORD')} != set(files):
            raise ValueError('Packaged cryptography file list mismatch')
        for relative, expected in files.items():
            path = site / relative
            if not path.resolve().is_relative_to(site) or path.is_symlink():
                raise ValueError('Invalid path in packaged cryptography closure')
            with path.open('rb') as content:
                if file_digest(content, 'sha256').hexdigest() != expected:
                    raise ValueError('Packaged cryptography checksum mismatch')
    import _cffi_backend
    import cryptography
    from cryptography.hazmat.bindings import _rust
    if any(not Path(module.__file__).resolve().is_relative_to(site)
           for module in (cryptography, _rust, _cffi_backend)):
        raise ValueError('Cryptography loaded outside the bundled runtime')
    return dict(status='ready_packaged', ready=True, version=cryptography.__version__,
                project_local=True, artifact_review='matching_installed_runtime_closure')


def preflight(root, release, args):
    machine = platform.machine()
    if sys.platform != 'linux' or machine != release['machine']:
        raise ValueError('Use the portable bundle for this Linux architecture')
    family, libc = platform.libc_ver()
    required_glibc = release.get('required_glibc', '2.34')
    if family != 'glibc' or tuple(map(int, libc.split('.')[:2])) < tuple(map(int, required_glibc.split('.'))):
        raise ValueError(f'This bundle requires Linux with glibc {required_glibc} or newer')
    if platform.python_version() != release['python']:
        raise ValueError('Bundled Python version mismatch')
    for name, artifact in release['wheels'].items():
        if metadata.version(name) != artifact['version']:
            raise ValueError(f'Bundled dependency version mismatch: {name}')
    packaged_crypto(root, release)
    if 'smart_runtime' in release:
        from .smart_runner import probe, runtime
        worker = runtime()
        if worker is None:
            raise ValueError('Bundled SMART worker is missing. Extract a complete copy of the bundle.')
        with worker.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != release['smart_runtime']['binary_sha256']:
                raise ValueError('Bundled SMART worker checksum mismatch.')
        try:
            probe()
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError('Bundled SMART worker could not start. Check the supported Linux versions.') from error
    import astropy.coordinates
    import erfa
    import numpy
    import ssl
    import yaml
    if 'opencv-python-headless' in release['wheels'] or 'opencv' in release:
        if 'opencv' in release:
            module = root/'runtime/lib/python3.14/site-packages/cv2.so'
            with module.open('rb') as stream:
                if file_digest(stream, 'sha256').hexdigest() != release['opencv']['binary_sha256']:
                    raise ValueError('Packaged OpenCV checksum mismatch')
        try:
            import cv2
        except ImportError as error:
            raise ValueError('Bundled OpenCV could not start. Check the supported Linux versions in Quick Start.') from error

        probe = numpy.zeros((8, 8), dtype=numpy.uint16)
        if cv2.cvtColor(probe, cv2.COLOR_BayerRGGB2RGB).shape != (8, 8, 3):
            raise ValueError('Bundled OpenCV could not decode a Bayer image')
    from .observing_time import site_zone
    site_zone('America/Regina')
    from contextlib import closing
    with closing(sqlite3.connect(':memory:')) as connection:
        connection.execute("CREATE VIRTUAL TABLE probe USING fts5(name, tokenize='trigram')")
    from .catalogue import DATABASE, OPEN_SKIES
    if any(not path.is_file() or not os.access(path, os.R_OK) for path in (DATABASE, OPEN_SKIES)):
        raise ValueError('Offline catalogue missing. Extract a complete copy of the bundle')
    from .settings import SettingsStore
    from .storage import Paths
    config = SettingsStore(args.config_dir).directory
    paths = Paths.read(config)
    paths.check_existing()
    if args.security_dir is not None:
        from dataclasses import replace
        from .storage import absolute
        replace(paths, security=absolute(args.security_dir)).check_existing()
    if any(path.resolve().is_relative_to(root) for path in vars(paths).values()):
        raise ValueError('Choose a persistent profile outside the extracted application')
    for path in vars(paths).values():
        parent = path
        while not parent.exists() and not parent.is_symlink():
            parent = parent.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise ValueError(f'Storage location is not writable: {path}')
    return config


def main():
    if sys.argv[1:2] == ['--manage']:
        from .management import main as manage
        return manage(sys.argv[2:])
    parser = argparse.ArgumentParser(
        prog='./launch', add_help=False, allow_abbrev=False,
        description='Asterielle portable launcher. Server options are listed below.',
    )
    parser.add_argument('-h', '--help', action='store_true', help='Show launcher and server options')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--preserve-catalogue-centres',type=Path,metavar='PREVIOUS_RELEASE',
                        help='Retain exact affected coordinates from an installed previous release and exit')
    action.add_argument('--check', action='store_true', help='Check the bundle and profile without starting Asterielle')
    action.add_argument('--check-pointing', action='store_true',
                        help='Check offline pointing support without starting Asterielle')
    action.add_argument('--print-service', action='store_true',
                        help='Print an optional systemd user unit without installing or starting it')
    parser.add_argument('--config-dir', '--data-dir', type=Path, help='Use an explicit persistent profile directory')
    parser.add_argument('--security-dir', type=Path, help='Use an explicit private certificate directory')
    args, remaining = parser.parse_known_args()
    if args.help:
        from .server import argument_parser

        parser.print_help()
        print()
        argument_parser(prog='./launch').print_help()
        return 0
    try:
        release = manifest(ROOT)
        config = preflight(ROOT, release, args)
        if release.get('pointing_support', {}).get('index_delivery') == 'observer-supplied':
            os.environ.setdefault('ASTERIELLE_POINTING_INDEX', str(config.absolute() / 'pointing-index'))
        version = release.get('version') or release['release']
        if args.preserve_catalogue_centres is not None:
            if remaining:
                raise ValueError('Catalogue preservation is an offline upgrade step and takes no server arguments')
            from .previous_centres import affected_ids, preserve

            edition, count = preserve(config, args.preserve_catalogue_centres)
            print(f'Preserved {count} of {len(affected_ids())} affected centres from {edition}. '
                  'Other centres were absent from that edition. Keep the previous release for rollback.')
            return 0
        if args.check_pointing:
            if remaining:
                raise ValueError('Offline pointing preflight takes no server arguments')
            from .blind_astrometry import probe
            probe()
            print('Offline pointing ready · pinned engine and indexes verified')
            return 0
        if args.check:
            print(f"Asterielle {version} · offline preflight passed · profile {config}")
            return 0
        if args.print_service:
            from .user_service import unit_text

            command = [ROOT / 'launch', '--config-dir', config]
            if args.security_dir is not None:
                command.extend(('--security-dir', args.security_dir))
            print(unit_text(ROOT, executable=(*command, *remaining)), end='')
            return 0
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        if release.get('version'):
            from .server import argument_parser
            parsed = argument_parser().parse_args(remaining)
            if any(getattr(parsed, name, False) for name in (
                    'development_tools','experimental_equipment','experimental_motion','manual_control',
                    'supervised_pointing','independent_pointing_proof','indoor_pointing_proof',
                    'indoor_observing','indoor_rehearsal','eq_qualification','supervised_survey',
                    'supervised_horizontal_test','first_light_acquisition','first_light_qualification_camera',
                    'first_light_receipt')) or any(getattr(parsed,name) is not None for name in (
                        'first_light_acquisition_camera','tracked_first_light_camera','observatory_poll_limit')):
                raise ValueError('Diagnostic hardware modes are unavailable in the public Alpha')
            if not remaining and (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')) and not os.environ.get('INVOCATION_ID'):
                os.environ['ASTERIELLE_OPEN_LOCAL_BROWSER'] = '1'
        from .server import main as serve
        serve()
    except (ValueError, RuntimeError, OSError, KeyError, ImportError, sqlite3.Error,
            metadata.PackageNotFoundError, subprocess.SubprocessError) as error:
        print(f'Asterielle could not start: {error}. Check the extracted bundle and profile permissions.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

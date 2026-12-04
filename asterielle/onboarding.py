# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Readiness/discovery information only. No key input or device communication."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent.parent


def crypto_readiness(root=ROOT):
    from .portable import MANIFEST, packaged_crypto
    root=Path(root).resolve()
    if (root/MANIFEST).exists():
        try:
            return packaged_crypto(root)
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            return {'status':'packaged_crypto_integrity_failed','ready':False}
    try:
        from scripts.review_crypto_wheel import environment_status
        status=environment_status()
    except Exception:
        return {'status':'crypto_backend_unavailable','ready':False}
    if status['status']!='ready_project_local':return dict(status,ready=False)
    try:
        def bounded(relative,limit):
            path=root/relative
            if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():raise ValueError
            with path.open('rb') as stream:data=stream.read(limit+1)
            if len(data)>limit:raise ValueError
            return data
        if (root/'data/cryptography/bundle.json').exists():
            from scripts.review_crypto_bundle import review_bundle
            from importlib import metadata, util
            import sys
            saved=json.loads(bounded('data/cryptography/bundle.json',1048576))
            records=[{key:r[key] for key in ('wheel','sha256','source_url')}
                     for r in saved['packages'].values()]
            reviewed,_=review_bundle(root/'.wheelhouse',records)
            if reviewed['packages']!=saved['packages']:raise ValueError
            expected=['# Reviewed offline runtime closure; see data/cryptography/bundle.json']
            for package,r in sorted(reviewed['packages'].items()):
                if metadata.version(package)!=r['version']:raise ValueError
                spec=util.find_spec(package)
                if spec is None or spec.origin is None or not Path(spec.origin).resolve().is_relative_to(Path(sys.prefix).resolve()):raise ValueError
                expected.append(f'{package}=={r["version"]} --hash=sha256:{r["sha256"]}')
            if bounded('requirements/cryptography.lock',65536).decode()!= '\n'.join(expected)+'\n':raise ValueError
            return dict(status,ready=True,artifact_review='matching_reviewed_runtime_closure')
        report=json.loads(bounded('data/cryptography/wheel.json',1048576))
        digest=report['sha256'];name=report['wheel'];source=urlsplit(report['source_url'])
        if (report['name']!='cryptography' or report['version']!='46.0.5'
                or report['reviewed_sha256']!=digest or not re.fullmatch('[0-9a-f]{64}',digest)
                or not re.fullmatch(r'cryptography-46\.0\.5-[A-Za-z0-9_.-]+\.whl',name)
                or source.scheme!='https' or source.hostname!='files.pythonhosted.org'
                or source.username or source.password or source.query or source.fragment
                or report['additional_requirements']):raise ValueError
        lock=bounded('requirements/cryptography.lock',65536).decode('utf-8')
        if f'cryptography==46.0.5 --hash=sha256:{digest}' not in lock:raise ValueError
        artifact=root/'.wheelhouse'/name
        if artifact.is_symlink() or not artifact.is_file() or artifact.stat().st_size>64*1024*1024:raise ValueError
        if not artifact.resolve().is_relative_to(root):raise ValueError
        sha=hashlib.sha256(bounded('.wheelhouse/'+name,64*1024*1024))
        if sha.hexdigest()!=digest:raise ValueError
        return dict(status,ready=True,artifact_review='matching_reviewed_digest')
    except Exception:
        return dict(status,status='reviewed_crypto_bundle_required',ready=False)


def readiness():
    return {'mode':'readiness_only','authenticated':False,'network_started':False,
            'crypto':crypto_readiness(),'discovery':'blocked',
            'message':'No telescope connection occurs here. Credentials stay in this browser.',
            'recovery':'See docs/crypto-installation.md; no dependency download or install is automatic.'}


def blocked_discovery():
    return {'state':'blocked','source':'unqualified','devices':[],
            'reason':'Live discovery requires reviewed firmware-specific responses and separate authorization. Enter an IP manually.'}

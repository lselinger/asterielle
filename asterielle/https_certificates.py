# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local X.509 provisioning using the reviewed PyCA runtime. No network or shell tools.

Private state is separate from the checkout and never serialized into API responses.
Versions are immutable; provisioning never replaces a running listener's certificate.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
from threading import Lock
import uuid

from .config_paths import directory_fd

REPOSITORY = Path(__file__).resolve().parent.parent
ID = re.compile(r'[0-9a-f]{32}\Z')
MAX_FILE = 65536


class CertificateProblem(ValueError):
    """A locally authored, display-safe reason; never PEM, a path or upstream text."""


def crypto():
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, rsa
    except ImportError:
        raise CertificateProblem('Local HTTPS generation needs the reviewed cryptography runtime. Use the complete Asterielle package; no OpenSSL commands are needed.') from None
    return x509, hashes, serialization, ec, rsa


def addresses(values):
    if type(values) is not list or not 1 <= len(values) <= 16 or any(type(v) is not str for v in values):
        raise CertificateProblem('Choose one to sixteen local IPv4 addresses')
    result = set()
    for value in values:
        try: address = ipaddress.IPv4Address(value)
        except ipaddress.AddressValueError: raise CertificateProblem('Use numeric local IPv4 addresses') from None
        if str(address) != value or address.is_unspecified or address.is_multicast or address.is_reserved or value == '255.255.255.255':
            raise CertificateProblem('Use local unicast IPv4 addresses')
        result.add(value)
    return sorted(result)


def identities(values):
    if type(values) is not list or not 1<=len(values)<=16:raise CertificateProblem('Choose one to sixteen DNS names or IP addresses')
    result=[]
    for value in values:
        if type(value) is not str:raise CertificateProblem('Invalid certificate identity')
        try:result.extend(addresses([value]));continue
        except CertificateProblem:pass
        try:name=value.rstrip('.').encode('idna').decode('ascii').lower()
        except UnicodeError:raise CertificateProblem('Invalid DNS name') from None
        if len(name)>253 or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',name) or all(c.isdigit() or c=='.' for c in name) or any(not 1<=len(p)<=63 or p.startswith('-') or p.endswith('-') for p in name.split('.')):raise CertificateProblem('Use a DNS hostname, not a URL or wildcard')
        result.append(name)
    return sorted(set(result))

def covers(cert,required):
    x509,*_=crypto()
    try:san=cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:return False
    ips={str(a) for a in san.get_values_for_type(x509.IPAddress)};dns=san.get_values_for_type(x509.DNSName)
    def match(name,pattern):
        name=name.lower();pattern=pattern.lower()
        return name==pattern or pattern.startswith('*.') and name.count('.')==pattern.count('.') and name.endswith(pattern[1:])
    return all(name in ips or any(match(name,p) for p in dns) for name in required)


def private_directory(path):
    """Create only missing directories, walk without symlinks, check the final owner."""
    path = Path(os.path.abspath(path))
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            try: os.mkdir(part, mode=0o700, dir_fd=fd)
            except FileExistsError: pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
        secure_directory(fd)
        return fd
    except BaseException:
        os.close(fd); raise


def secure_directory(fd):
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise CertificateProblem('Certificate directories must be private to this user (0700)')


def child_directory(fd, name, *, create=False):
    if create:
        try: os.mkdir(name, 0o700, dir_fd=fd)
        except FileExistsError: pass
    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    try: secure_directory(child)
    except BaseException: os.close(child); raise
    return child


def open_file(fd, name):
    raw = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        info = os.fstat(raw)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > MAX_FILE:
            raise CertificateProblem('Certificate files must be bounded, private regular files (0600)')
        return raw
    except BaseException: os.close(raw); raise


def read_file(fd, name):
    raw = open_file(fd, name)
    try:
        data = os.read(raw, MAX_FILE + 1)
        if len(data) > MAX_FILE: raise CertificateProblem('Certificate file too large')
        return data
    finally: os.close(raw)


def validate_key(key):
    _, _, _, ec, rsa = crypto()
    if not (isinstance(key, ec.EllipticCurvePrivateKey) and key.key_size >= 256 or
            isinstance(key, rsa.RSAPrivateKey) and key.key_size >= 2048):
        raise CertificateProblem('Use an RSA key of at least 2048 bits or an elliptic-curve key of at least 256 bits')


def validate_leaf(chain, key, required):
    x509, _, serialization, _, _ = crypto()
    if not 1 <= len(chain) <= 4: raise CertificateProblem('Use a server certificate and at most three issuer certificates')
    validate_key(key)
    cert = chain[0]; now = datetime.now(timezone.utc)
    if cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo):
        raise CertificateProblem('The server certificate and private key do not match')
    try:
        if cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca: raise CertificateProblem('Use a server certificate, not a CA certificate')
        if x509.oid.ExtendedKeyUsageOID.SERVER_AUTH not in cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value: raise CertificateProblem('Certificate must allow TLS server authentication')
        cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        if not covers(cert,required): raise CertificateProblem('Certificate must cover every selected DNS name or IP address')
    except x509.ExtensionNotFound: raise CertificateProblem('Server certificate needs IP subject alternative names and server authentication usage') from None
    for item in chain:
        if not item.not_valid_before_utc <= now < item.not_valid_after_utc: raise CertificateProblem('Certificate is expired or not yet valid')
        if item.signature_hash_algorithm is not None and item.signature_hash_algorithm.name not in ('sha256','sha384','sha512'):
            raise CertificateProblem('Certificate uses an unsupported signature digest')
    for index, issuer in enumerate(chain[1:], 1):
        try:
            constraints = issuer.extensions.get_extension_for_class(x509.BasicConstraints).value
            if not constraints.ca or constraints.path_length is not None and index - 1 > constraints.path_length: raise CertificateProblem()
            if not issuer.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign: raise CertificateProblem()
            chain[index-1].verify_directly_issued_by(issuer)
        except Exception: raise CertificateProblem('Issuer chain could not be validated') from None
    return cert


class CertificateStore:
    def __init__(self, config_directory, *, root=None):
        # A stable user store lets a configuration keep its certificate version
        # when the portable application/configuration directory moves.
        if root is None:
            from .storage import xdg
            root = xdg('XDG_DATA_HOME','.local/share')/'https'
        self.root = Path(os.path.abspath(root)); self.lock = Lock()
        resolved = self.root.resolve()
        if resolved == REPOSITORY or REPOSITORY in resolved.parents or self.root in (Path('/'), Path('/tmp'), Path.home()):
            raise CertificateProblem('Private certificates must use a dedicated user data directory outside the repository')

    @contextmanager
    def _root(self, *, create=False):
        fd = private_directory(self.root) if create else directory_fd(self.root)
        try: secure_directory(fd); yield fd
        finally: os.close(fd)

    @contextmanager
    def _version(self, category, identifier):
        if type(identifier) is not str or not ID.fullmatch(identifier): raise CertificateProblem('Invalid certificate version')
        with self._root() as root:
            parent = child_directory(root, category)
            try: fd = child_directory(parent, identifier)
            finally: os.close(parent)
            try: yield fd
            finally: os.close(fd)

    @contextmanager
    def _writer(self):
        if not self.lock.acquire(blocking=False): raise RuntimeError('Certificate setup is already running')
        try:
            with self._root(create=True) as root:
                try: guard = os.open('provision.lock', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root)
                except FileExistsError: raise RuntimeError('Certificate setup is running or was interrupted; existing files are preserved') from None
                identity=os.fstat(guard).st_ino
                try: yield root
                finally:
                    try:
                        if os.stat('provision.lock',dir_fd=root,follow_symlinks=False).st_ino != identity:raise RuntimeError('Certificate setup lock changed; no blind cleanup')
                        os.unlink('provision.lock',dir_fd=root)
                    finally:os.close(guard)
        finally: self.lock.release()

    def _publish(self, root, category, files):
        parent = child_directory(root, category, create=True)
        try:
            if len(os.listdir(parent)) >= (8 if category == 'authorities' else 64): raise CertificateProblem('Certificate version limit reached; preserve the existing store and review it locally')
            identifier = uuid.uuid4().hex; pending = '.pending-' + identifier
            os.mkdir(pending, 0o700, dir_fd=parent); fd = child_directory(parent, pending)
            written = []; published = False
            try:
                for name, data in files.items():
                    if len(data) > MAX_FILE: raise CertificateProblem('Certificate file too large')
                    raw = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    written.append(name)
                    with os.fdopen(raw, 'wb') as out: out.write(data); out.flush(); os.fsync(out.fileno())
                os.fsync(fd); os.rename(pending, identifier, src_dir_fd=parent, dst_dir_fd=parent); published = True; os.fsync(parent)
            except BaseException:
                if not published:
                    for name in written: os.unlink(name, dir_fd=fd)
                    os.rmdir(pending, dir_fd=parent)
                raise
            finally: os.close(fd)
            return identifier
        finally: os.close(parent)

    def _metadata(self, identifier):
        with self._version('certificates', identifier) as fd:
            metadata = json.loads(read_file(fd, 'metadata.json'))
            if type(metadata) is not dict or set(metadata) != {'source','ca_id'} or metadata['source'] not in ('generated','imported') or metadata['ca_id'] is not None and (type(metadata['ca_id']) is not str or not ID.fullmatch(metadata['ca_id'])):
                raise CertificateProblem('Invalid certificate metadata')
            return metadata, read_file(fd, 'server.pem')

    def generate(self, values, *, previous_id=None, new_authority=False):
        required = identities(values)
        if previous_id is not None and (type(previous_id) is not str or not ID.fullmatch(previous_id)):raise CertificateProblem('Invalid previous certificate version')
        if type(new_authority) is not bool: raise CertificateProblem('Explicit certificate option required')
        x509, hashes, serialization, ec, _ = crypto()
        from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
        now = datetime.now(timezone.utc)
        def pem(key): return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        with self._writer() as root:
            old = self._metadata(previous_id)[0] if previous_id else {}
            ca_id = old.get('ca_id') if not new_authority else None
            if ca_id:
                with self._version('authorities', ca_id) as fd:
                    ca = x509.load_pem_x509_certificate(read_file(fd, 'ca.pem'))
                    ca_key = serialization.load_pem_private_key(read_file(fd, 'ca-key.pem'), password=None)
                validate_key(ca_key)
                if ca.not_valid_before_utc>now:raise CertificateProblem('The local authority is not valid yet; check this computer’s clock')
                if ca.not_valid_after_utc < now + timedelta(days=31): raise CertificateProblem('The local authority expires soon. Explicitly create a new authority and trust it on your clients.')
                if ca.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo) != ca_key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo): raise CertificateProblem('Local authority key does not match')
            else:
                ca_key = ec.generate_private_key(ec.SECP256R1())
                name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Asterielle Local Authority '+uuid.uuid4().hex[:8])])
                ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=1825))
                    .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True)
                    .add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),critical=True)
                    .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),critical=False).sign(ca_key,hashes.SHA256()))
                ca_id = self._publish(root,'authorities',{'ca.pem':ca.public_bytes(serialization.Encoding.PEM),'ca-key.pem':pem(ca_key)})
            key = ec.generate_private_key(ec.SECP256R1())
            cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Asterielle Observatory')]))
                .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(minutes=5)).not_valid_after(min(now+timedelta(days=365),ca.not_valid_after_utc-timedelta(days=1)))
                .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
                .add_extension(x509.KeyUsage(True,False,False,False,False,False,False,False,False),critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address(a)) if re.fullmatch(r'[0-9.]+',a) else x509.DNSName(a) for a in sorted(set(required)|{'127.0.0.1','localhost'})]),critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),critical=False).sign(ca_key,hashes.SHA256()))
            identifier = self._publish(root,'certificates',{'server.pem':cert.public_bytes(serialization.Encoding.PEM),'server-key.pem':pem(key),
                'root-ca.pem':ca.public_bytes(serialization.Encoding.PEM),'metadata.json':json.dumps(dict(source='generated',ca_id=ca_id)).encode()})
        return self.describe(identifier,required=required)

    def import_server(self, certificate, private_key, values, *, require_complete=False):
        required = identities(values)
        if type(certificate) is not str or type(private_key) is not str or not 1 <= len(certificate) <= MAX_FILE or not 1 <= len(private_key) <= MAX_FILE:
            raise CertificateProblem('Select bounded server certificate and private key files')
        x509, _, serialization, _, _ = crypto()
        try:
            chain = x509.load_pem_x509_certificates(certificate.encode('ascii'))
            key = serialization.load_pem_private_key(private_key.encode('ascii'), password=None)
        except Exception: raise CertificateProblem('Select valid PEM certificates and an unencrypted PEM server key') from None
        validate_leaf(chain,key,required)
        if require_complete:
            last=chain[-1]
            if last.subject==last.issuer:
                try:
                    if not last.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:raise ValueError()
                    last.verify_directly_issued_by(last)
                except Exception:raise CertificateProblem('Supply a complete issuer chain ending in a CA certificate') from None
            else:
                roots=ssl.create_default_context().get_ca_certs(binary_form=True)
                complete=False
                for data in roots:
                    issuer=x509.load_der_x509_certificate(data)
                    try:last.verify_directly_issued_by(issuer);complete=True;break
                    except Exception:pass
                if not complete:raise CertificateProblem('Issuer chain is incomplete; supply intermediates and private root, or a system-trusted chain')
        files = {'server.pem':b''.join(c.public_bytes(serialization.Encoding.PEM) for c in chain),
            'server-key.pem':key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()),
            'metadata.json':json.dumps(dict(source='imported',ca_id=None)).encode()}
        root = chain[-1]
        if len(chain)>1 and root.subject==root.issuer:
            try: root.verify_directly_issued_by(root)
            except Exception: raise CertificateProblem('Root CA signature could not be verified') from None
            files['root-ca.pem'] = root.public_bytes(serialization.Encoding.PEM)
        with self._writer() as fd: identifier = self._publish(fd,'certificates',files)
        return self.describe(identifier,required=required)

    def describe(self, identifier, *, required=()):
        if identifier is None: return dict(id=None,state='missing',valid=False,ca_available=False,reason='Generate local HTTPS here, or import your server certificate on this computer.')
        x509, hashes, _, _, _ = crypto()
        metadata, data = self._metadata(identifier); cert = x509.load_pem_x509_certificates(data)[0]
        now = datetime.now(timezone.utc); ips = [str(a) for a in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)]
        valid = cert.not_valid_before_utc <= now < cert.not_valid_after_utc
        covered = covers(cert,required)
        try:
            ca_data = self.public_ca(identifier); ca = x509.load_pem_x509_certificate(ca_data)
        except FileNotFoundError: ca = None
        return dict(id=identifier,source=metadata['source'],state='expired' if cert.not_valid_after_utc<=now else 'not_yet_valid' if cert.not_valid_before_utc>now else 'address_mismatch' if not covered else 'expiring' if cert.not_valid_after_utc-now<timedelta(days=30) else 'valid',
            valid=valid and covered,addresses=ips,dns_names=cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName),valid_from=cert.not_valid_before_utc.isoformat(),expires_at=cert.not_valid_after_utc.isoformat(),
            days_remaining=max(0,(cert.not_valid_after_utc-now).days),fingerprint_sha256=cert.fingerprint(hashes.SHA256()).hex(),
            ca_available=ca is not None,ca_fingerprint_sha256=ca.fingerprint(hashes.SHA256()).hex() if ca else None,
            ca_expires_at=ca.not_valid_after_utc.isoformat() if ca else None,trust='Install and verify this public CA on each client; trust is not detectable by the server.' if ca else 'No public CA is attached. Use the certificate issuer’s trust instructions.')

    def public_ca(self, identifier):
        with self._version('certificates',identifier) as fd: data = read_file(fd,'root-ca.pem')
        x509, _, serialization, _, _ = crypto()
        cert = x509.load_pem_x509_certificate(data)
        if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca: raise CertificateProblem('Public CA certificate required')
        return cert.public_bytes(serialization.Encoding.PEM)

    def tls_context(self, identifier, required):
        if not self.describe(identifier,required=required)['valid']: raise CertificateProblem('HTTPS certificate is expired, not ready or does not cover the selected addresses. Renew it locally; HTTP fallback is disabled.')
        x509, _, serialization, _, _ = crypto()
        with self._version('certificates',identifier) as fd:
            chain = x509.load_pem_x509_certificates(read_file(fd,'server.pem'))
            key = serialization.load_pem_private_key(read_file(fd,'server-key.pem'),password=None)
            validate_leaf(chain,key,required)
            handles = []
            try:
                for name in ('server.pem','server-key.pem'):handles.append(open_file(fd,name))
                context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.minimum_version=ssl.TLSVersion.TLSv1_2
                context.load_cert_chain(*(f'/proc/self/fd/{h}' for h in handles))
                return context
            finally:
                for handle in handles: os.close(handle)

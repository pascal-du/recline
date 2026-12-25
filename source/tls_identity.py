"""Per-installation HTTPS identity. Never installs trust or downloads certificates."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import re
import ssl
import tempfile
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


class CertificateError(RuntimeError):
    pass


@dataclass(frozen=True)
class TLSIdentity:
    context: ssl.SSLContext
    certificate_der: bytes
    name: str
    fingerprint: str


DNS_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def default_directory():
    return Path.home() / "Library/Application Support/Recline/HTTPS"


def normalized_dns_names(dns_names):
    names = []
    for value in dns_names:
        if type(value) is not str:
            raise ValueError("Certificate DNS names must be strings")
        name = value.strip().lower().rstrip(".")
        if not DNS_NAME.fullmatch(name):
            raise ValueError("Certificate DNS names must be local hostnames")
        names.append(name)
    return tuple(sorted(set(names)))


def certificate_profile(certificate_der, name):
    """Export only the public root, in an explicitly removable iPhone profile."""
    certificate = x509.load_der_x509_certificate(certificate_der)
    digest = certificate.fingerprint(hashes.SHA256()).hex()
    identifier = "local.recline.certificate." + digest
    return plistlib.dumps({
        "PayloadType": "Configuration", "PayloadVersion": 1,
        "PayloadIdentifier": identifier, "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_OID, identifier)),
        "PayloadDisplayName": name, "PayloadOrganization": "Recline",
        "PayloadDescription": "Trust this Mac's Recline HTTPS connection. Contains only its public root certificate.",
        "PayloadRemovalDisallowed": False,
        "PayloadContent": [{
            "PayloadType": "com.apple.security.root", "PayloadVersion": 1,
            "PayloadIdentifier": identifier + ".root", "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_OID, identifier + ".root")),
            "PayloadDisplayName": name, "PayloadContent": certificate_der,
        }],
    })


def _pem_key(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")


def _pem_cert(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _public(key):
    return key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def _atomic_write(path, data):
    # Temp files are private from creation, including before the atomic replace.
    fd, temporary = tempfile.mkstemp(prefix=".recline-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class CertificateStore:
    def __init__(self, directory=None, clock=None):
        self.directory = Path(directory) if directory is not None else default_directory()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def ensure(self, host, context=None, dns_names=()):
        """Reuse the CA; renew a short-lived leaf for the selected IP and names.

        Corrupt/expired existing roots fail closed instead of silently replacing
        an identity the user has already trusted on their phone.
        """
        try:
            address = ipaddress.IPv4Address(host)
            names = normalized_dns_names(dns_names)
            if self.directory.is_symlink():
                raise ValueError("Certificate folder must not be a symlink")
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.directory.chmod(0o700)
            descriptor = os.open(self.directory / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, "wb") as lock:
                os.fchmod(lock.fileno(), 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX)
                return self._ensure(address, context, names)
        except Exception as exc:
            raise CertificateError("HTTPS certificate setup failed. Check Recline's certificate files and system date; "
                                   "the server has not fallen back to HTTP.") from exc

    def _ensure(self, address, context, dns_names=()):
        now = self.clock()
        if self.directory.is_symlink():
            raise ValueError("Certificate folder must not be a symlink")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.directory.chmod(0o700)
        identity_file = self.directory / "identity.json"
        if identity_file.is_symlink():
            raise ValueError("Identity must not be a symlink")
        if identity_file.exists():
            identity_file.chmod(0o600)
            if identity_file.stat().st_size > 65536:
                raise ValueError("Invalid identity size")
            data = json.loads(identity_file.read_text())
            if data["schema"] != 1:
                raise ValueError("Unknown identity format")
            root = x509.load_pem_x509_certificate(data["root_certificate"].encode())
            root_key = serialization.load_pem_private_key(data["root_key"].encode(), None)
            if not isinstance(root_key, ec.EllipticCurvePrivateKey) or root_key.curve.name != "secp256r1":
                raise ValueError("Unsupported root key")
            if root.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != _public(root_key):
                raise ValueError("Root key mismatch")
            root.verify_directly_issued_by(root)
            if not root.not_valid_before_utc <= now < root.not_valid_after_utc - timedelta(days=1):
                raise ValueError("Root expired or clock incorrect")
            constraints = root.extensions.get_extension_for_class(x509.BasicConstraints).value
            if not constraints.ca or constraints.path_length != 0:
                raise ValueError("Invalid root constraints")
        else:
            if any((self.directory / name).exists() for name in ("server-chain.pem", "server-key.pem")):
                raise ValueError("Existing identity is missing; restore it rather than replacing trust")
            # A random name makes different Macs distinguishable on the iPhone.
            name = f"Recline {os.urandom(4).hex().upper()} Local CA"
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
            root_key = ec.generate_private_key(ec.SECP256R1())
            root = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                    .public_key(root_key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1825))
                    .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                    .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                    .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), critical=False)
                    .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False)
                    .sign(root_key, hashes.SHA256()))
            data = {"schema": 1, "root_key": _pem_key(root_key), "root_certificate": _pem_cert(root)}

        renew = True
        if "server_certificate" in data and "server_key" in data:
            leaf = x509.load_pem_x509_certificate(data["server_certificate"].encode())
            leaf_key = serialization.load_pem_private_key(data["server_key"].encode(), None)
            leaf.verify_directly_issued_by(root)
            if leaf.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != _public(leaf_key):
                raise ValueError("Server key mismatch")
            names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            current_dns = tuple(sorted(name.lower() for name in names.get_values_for_type(x509.DNSName)))
            renew = (names.get_values_for_type(x509.IPAddress) != [address]
                     or current_dns != dns_names
                     or not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc - timedelta(days=7))
        if renew:
            leaf_key = ec.generate_private_key(ec.SECP256R1())
            leaf = (x509.CertificateBuilder()
                    .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Recline local server")]))
                    .issuer_name(root.subject).public_key(leaf_key.public_key())
                    .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
                    .not_valid_after(min(now + timedelta(days=90), root.not_valid_after_utc))
                    .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                    .add_extension(x509.SubjectAlternativeName(
                        [x509.IPAddress(address), *[x509.DNSName(name) for name in dns_names]]), critical=False)
                    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                    .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
                    .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False)
                    .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf_key.public_key()), critical=False)
                    .sign(root_key, hashes.SHA256()))
            data.update(server_key=_pem_key(leaf_key), server_certificate=_pem_cert(leaf))
            _atomic_write(identity_file, json.dumps(data).encode())

        # These files are TLS working copies, never offered by the HTTP server.
        cert_file, key_file = self.directory / "server-chain.pem", self.directory / "server-key.pem"
        _atomic_write(cert_file, (data["server_certificate"] + data["root_certificate"]).encode())
        _atomic_write(key_file, data["server_key"].encode())
        context = context or ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert_file, key_file)
        fingerprint = ":".join(f"{byte:02X}" for byte in root.fingerprint(hashes.SHA256()))
        return TLSIdentity(context, root.public_bytes(serialization.Encoding.DER),
                           root.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value, fingerprint)

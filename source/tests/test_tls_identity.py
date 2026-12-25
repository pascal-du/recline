"""Certificate persistence, renewal, scope and public export; no OS trust changes."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import plistlib
import ssl
import tempfile
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtendedKeyUsageOID

from tls_identity import CertificateStore, CertificateError, certificate_profile


class CertificateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name) / "HTTPS"
        self.now = datetime.now(timezone.utc)
        self.store = CertificateStore(self.directory, clock=lambda: self.now)

    def tearDown(self):
        self.temporary.cleanup()

    def data(self):
        return json.loads((self.directory / "identity.json").read_text())

    def test_private_keys_permissions_and_short_lived_ip_certificate(self):
        identity = self.store.ensure("192.168.1.25")
        data = self.data()
        root = x509.load_der_x509_certificate(identity.certificate_der)
        leaf = x509.load_pem_x509_certificate(data["server_certificate"].encode())
        leaf.verify_directly_issued_by(root)
        self.assertEqual(leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)[0].compressed, "192.168.1.25")
        self.assertIn(ExtendedKeyUsageOID.SERVER_AUTH, leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)
        self.assertFalse(leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        self.assertLessEqual(leaf.not_valid_after_utc - self.now, timedelta(days=90))
        self.assertEqual(identity.context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        for path in self.directory.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_restart_and_ip_change_preserve_the_trusted_root(self):
        first = self.store.ensure("192.168.1.25")
        first_leaf = self.data()["server_certificate"]
        second = CertificateStore(self.directory).ensure("192.168.1.25")
        self.assertEqual(first.certificate_der, second.certificate_der)
        self.assertEqual(first_leaf, self.data()["server_certificate"])
        changed = self.store.ensure("10.0.0.5")
        self.assertEqual(first.certificate_der, changed.certificate_der)
        self.assertNotEqual(first_leaf, self.data()["server_certificate"])

    def test_local_name_is_added_without_replacing_the_trusted_root(self):
        first = self.store.ensure("192.168.1.25")
        first_leaf = self.data()["server_certificate"]
        named = self.store.ensure("192.168.1.25", dns_names=("Pascals-MacBook-Pro.local",))
        leaf = x509.load_pem_x509_certificate(self.data()["server_certificate"].encode())
        names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(first.certificate_der, named.certificate_der)
        self.assertNotEqual(first_leaf, self.data()["server_certificate"])
        self.assertEqual(names.get_values_for_type(x509.DNSName), ["pascals-macbook-pro.local"])
        moved = self.store.ensure("10.0.0.5", dns_names=("pascals-macbook-pro.local",))
        moved_leaf = x509.load_pem_x509_certificate(self.data()["server_certificate"].encode())
        moved_names = moved_leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(named.certificate_der, moved.certificate_der)
        self.assertEqual(moved_names.get_values_for_type(x509.IPAddress)[0].compressed, "10.0.0.5")
        self.assertEqual(moved_names.get_values_for_type(x509.DNSName), ["pascals-macbook-pro.local"])

    def test_leaf_renewal_reloads_existing_context_without_changing_phone_trust(self):
        first = self.store.ensure("192.168.1.25")
        first_leaf = self.data()["server_certificate"]
        self.now += timedelta(days=84)
        renewed = self.store.ensure("192.168.1.25", context=first.context)
        self.assertIs(first.context, renewed.context)
        self.assertEqual(first.certificate_der, renewed.certificate_der)
        self.assertNotEqual(first_leaf, self.data()["server_certificate"])

    def test_profile_contains_only_public_root_and_is_removable(self):
        identity = self.store.ensure("192.168.1.25")
        encoded = certificate_profile(identity.certificate_der, identity.name)
        profile = plistlib.loads(encoded)
        self.assertFalse(profile["PayloadRemovalDisallowed"])
        self.assertEqual(len(profile["PayloadContent"]), 1)
        payload = profile["PayloadContent"][0]
        self.assertEqual(payload["PayloadType"], "com.apple.security.root")
        self.assertEqual(payload["PayloadContent"], identity.certificate_der)
        self.assertNotIn(b"PRIVATE KEY", encoded)
        self.assertEqual(encoded, certificate_profile(identity.certificate_der, identity.name))

    def test_each_installation_has_a_different_root(self):
        first = self.store.ensure("192.168.1.25")
        second = CertificateStore(self.directory.parent / "another-mac").ensure("192.168.1.25")
        self.assertNotEqual(first.certificate_der, second.certificate_der)
        self.assertNotEqual(first.name, second.name)

    def test_concurrent_startups_share_one_persisted_root(self):
        def create(_):
            return CertificateStore(self.directory).ensure("192.168.1.25").certificate_der
        with ThreadPoolExecutor(max_workers=2) as pool:
            roots = list(pool.map(create, range(2)))
        self.assertEqual(roots[0], roots[1])

    def test_missing_identity_does_not_replace_existing_working_certificates(self):
        self.store.ensure("192.168.1.25")
        (self.directory / "identity.json").unlink()
        with self.assertRaises(CertificateError):
            self.store.ensure("192.168.1.25")

    def test_corrupt_identity_never_silently_replaces_a_trusted_root(self):
        self.store.ensure("192.168.1.25")
        path = self.directory / "identity.json"
        path.write_text("broken")
        with self.assertRaises(CertificateError):
            self.store.ensure("192.168.1.25")
        self.assertEqual(path.read_text(), "broken")

    def test_expired_root_requires_deliberate_new_trust_setup(self):
        self.store.ensure("192.168.1.25")
        original = self.data()["root_certificate"]
        self.now += timedelta(days=1826)
        with self.assertRaises(CertificateError):
            self.store.ensure("192.168.1.25")
        self.assertEqual(original, self.data()["root_certificate"])

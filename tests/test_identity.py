import unittest

from openswarm.identity import (
    decode_key, encode_key, fingerprint, generate_private_key,
    public_key_from_private, sign, verify,
)


class IdentityTests(unittest.TestCase):
    def test_ed25519_signature_round_trip(self):
        private = generate_private_key()
        public = public_key_from_private(private)
        message = b"openswarm signed message"
        signature = sign(private, message)
        self.assertTrue(verify(public, message, signature))
        self.assertFalse(verify(public, message + b"!", signature))
        self.assertEqual(decode_key(encode_key(public)), public)

    def test_fingerprint_is_stable_and_sha256_sized(self):
        public = public_key_from_private(generate_private_key())
        self.assertEqual(len(fingerprint(public)), 64)
        self.assertEqual(fingerprint(public), fingerprint(public))

    def test_malformed_base64url_key_is_rejected(self):
        with self.assertRaises(ValueError):
            decode_key("%%%not-a-key%%%")

    def test_invalid_public_key_length_is_rejected(self):
        with self.assertRaises(ValueError):
            fingerprint(b"short")


if __name__ == "__main__":
    unittest.main()

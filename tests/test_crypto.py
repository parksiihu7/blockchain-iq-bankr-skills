"""Keccak-256, secp256k1 and EIP-712 against published vectors.

The EIP-712 vector was cross-checked byte for byte against ``eth-account``
(``Account.sign_typed_data``) when this package was written; it is frozen here so
a change to the hashing or the signature encoding breaks loudly.
"""

from __future__ import annotations

import unittest

from biq_x402.crypto import eip712, keccak_256, secp256k1

TEST_KEY = int("0x" + "11" * 32, 16)
TEST_ADDRESS = "0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e"
NONCE = "0x" + "22" * 32


class KeccakTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(keccak_256(b"").hex(),
                         "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")

    def test_abc(self):
        self.assertEqual(keccak_256(b"abc").hex(),
                         "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45")

    def test_sentence(self):
        self.assertEqual(keccak_256(b"The quick brown fox jumps over the lazy dog").hex(),
                         "4d741b6f1eb29cb2a9b9911c82f56fa8d73b04959d3d9d222895df6c0b28aa15")

    def test_multi_block(self):
        # 200 bytes spans two absorb blocks (rate 136); compare with the one-shot
        data = bytes(range(200))
        self.assertEqual(len(keccak_256(data)), 32)
        self.assertNotEqual(keccak_256(data), keccak_256(data[:-1]))


class AddressTests(unittest.TestCase):
    def test_known_address(self):
        self.assertEqual(secp256k1.private_key_to_address(TEST_KEY), TEST_ADDRESS)

    def test_private_key_one(self):
        self.assertEqual(secp256k1.private_key_to_address(1).lower(),
                         "0x7e5f4552091a69125d5dfcb7b8c2659029395bdf")

    def test_checksum_is_mixed_case(self):
        address = secp256k1.to_checksum_address(TEST_ADDRESS.lower())
        self.assertEqual(address, TEST_ADDRESS)
        self.assertNotEqual(address, address.lower())

    def test_rejects_bad_keys(self):
        for bad in ("", "0x00", "11" * 31, "zz" * 32):
            with self.assertRaises(ValueError):
                secp256k1.parse_private_key(bad)

    def test_parse_accepts_bare_hex(self):
        self.assertEqual(secp256k1.parse_private_key("11" * 32), TEST_KEY)


class SignatureTests(unittest.TestCase):
    def setUp(self):
        self.digest = keccak_256(b"biq test digest")

    def test_sign_and_recover(self):
        signature = secp256k1.sign_digest(self.digest, TEST_KEY)
        self.assertEqual(len(signature), 65)
        self.assertIn(signature[64], (27, 28))
        self.assertEqual(secp256k1.recover_address(self.digest, signature), TEST_ADDRESS)

    def test_deterministic(self):
        first = secp256k1.sign_digest(self.digest, TEST_KEY)
        second = secp256k1.sign_digest(self.digest, TEST_KEY)
        self.assertEqual(first, second)

    def test_low_s(self):
        signature = secp256k1.sign_digest(self.digest, TEST_KEY)
        s = int.from_bytes(signature[32:64], "big")
        self.assertLessEqual(s, secp256k1.N // 2)

    def test_wrong_digest_does_not_verify(self):
        signature = secp256k1.sign_digest(self.digest, TEST_KEY)
        other = keccak_256(b"another digest")
        self.assertFalse(secp256k1.verify_digest(other, signature, TEST_ADDRESS))

    def test_rejects_short_signature(self):
        with self.assertRaises(ValueError):
            secp256k1.recover_public_key(self.digest, b"\x01" * 64)


class Eip712Tests(unittest.TestCase):
    def test_type_strings(self):
        self.assertEqual(
            eip712.encode_type(eip712.TRANSFER_WITH_AUTHORIZATION, eip712.TRANSFER_WITH_AUTHORIZATION_FIELDS),
            "TransferWithAuthorization(address from,address to,uint256 value,uint256 validAfter,"
            "uint256 validBefore,bytes32 nonce)",
        )

    def test_domain_separator(self):
        separator = eip712.domain_separator("USD Coin", "2", 8453, USDC_BASE)
        self.assertEqual(separator.hex(),
                         "02fa7265e7c5d81118673727957699e4d68f74cd74b7db77da710fe8a2c7834f")

    def test_transfer_digest_regression_vector(self):
        signature, digest = eip712.sign_transfer_authorization(
            private_key=TEST_KEY, name="USD Coin", version="2", chain_id=8453,
            verifying_contract=USDC_BASE, from_address=TEST_ADDRESS, to_address=PAY_TO,
            value=10000, valid_after=1700000000, valid_before=1700000300, nonce=NONCE,
        )
        self.assertEqual(digest.hex(),
                         "5bc2632d7248755e4fb767b9597722a26d94e35c15354e599c312ac7b40a8f96")
        self.assertEqual(
            signature,
            "0xf6b4b69acdf55864c98a8a3c624adae2b6db9366f7c51be5950b0e7e018c8793"
            "397a5cc146ad407e0226b4c98fabaf7d6aed47e83b7884d92755ccf5cac8dd941c",
        )

    def test_amount_changes_digest(self):
        _, digest = eip712.sign_transfer_authorization(
            private_key=TEST_KEY, name="USD Coin", version="2", chain_id=8453,
            verifying_contract=USDC_BASE, from_address=TEST_ADDRESS, to_address=PAY_TO,
            value=10001, valid_after=1700000000, valid_before=1700000300, nonce=NONCE,
        )
        self.assertNotEqual(digest.hex(),
                            "5bc2632d7248755e4fb767b9597722a26d94e35c15354e599c312ac7b40a8f96")

    def test_nonce_uniqueness(self):
        nonces = {eip712.new_nonce() for _ in range(50)}
        self.assertEqual(len(nonces), 50)
        self.assertTrue(all(len(nonce) == 66 for nonce in nonces))

    def test_units(self):
        self.assertEqual(eip712.gwei_units("10000"), "0.01")
        self.assertEqual(eip712.gwei_units("1250000"), "1.25")
        self.assertEqual(eip712.gwei_units("1000000"), "1")


if __name__ == "__main__":
    unittest.main()

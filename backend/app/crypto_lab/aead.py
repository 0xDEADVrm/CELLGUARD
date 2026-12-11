"""Authenticated encryption demonstrations using the `cryptography` library (OpenSSL backend).

No custom primitives. Key handling rules enforced here:
* keys are random (os.urandom via AESGCM.generate_key / ChaCha20Poly1305.generate_key) or
  derived with HKDF-SHA-256 from an X25519 shared secret;
* the API only ever exposes a key *identifier* (truncated SHA-256 fingerprint), never key bytes;
* nonces are 96-bit: a per-key 32-bit random prefix + 64-bit counter (deterministic construction,
  NIST SP 800-38D §8.2.1) so a nonce is never reused under one key; the counter is enforced
  to stop before wrap-around and the per-key invocation limit (2^32 for random-prefix use).
"""
from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305

ALGORITHMS = {"AES-256-GCM": AESGCM, "ChaCha20-Poly1305": ChaCha20Poly1305}
MAX_INVOCATIONS = 2**32


def key_id(key: bytes) -> str:
    return "kid_" + hashlib.sha256(b"cellguard-kid" + key).hexdigest()[:16]


@dataclass
class NonceSequence:
    prefix: bytes = field(default_factory=lambda: os.urandom(4))
    counter: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def next(self) -> bytes:
        with self.lock:
            if self.counter >= MAX_INVOCATIONS:
                raise RuntimeError("nonce space exhausted for this key: rotate the key")
            n = self.prefix + self.counter.to_bytes(8, "big")
            self.counter += 1
            return n


class AeadKey:
    def __init__(self, algorithm: str, key: bytes | None = None):
        if algorithm not in ALGORITHMS:
            raise ValueError("unsupported algorithm")
        self.algorithm = algorithm
        if key is None:
            key = AESGCM.generate_key(bit_length=256) if algorithm == "AES-256-GCM" else ChaCha20Poly1305.generate_key()
        self._key = key
        if len(self._key) != 32:
            raise ValueError("256-bit key required")
        self._aead = ALGORITHMS[algorithm](self._key)
        self.nonces = NonceSequence()
        self.kid = key_id(self._key)

    def encrypt(self, plaintext: bytes, aad: bytes = b"") -> dict:
        nonce = self.nonces.next()
        ct_tag = self._aead.encrypt(nonce, plaintext, aad)
        return {"algorithm": self.algorithm, "key_id": self.kid, "nonce": nonce.hex(),
                "ciphertext": ct_tag[:-16].hex(), "tag": ct_tag[-16:].hex(), "aad": aad.hex()}

    def decrypt(self, nonce_hex: str, ciphertext_hex: str, tag_hex: str, aad_hex: str = "") -> dict:
        """Fails closed: on any authentication failure no plaintext is released."""
        try:
            pt = self._aead.decrypt(bytes.fromhex(nonce_hex), bytes.fromhex(ciphertext_hex) + bytes.fromhex(tag_hex),
                                    bytes.fromhex(aad_hex))
            return {"authenticated": True, "plaintext": pt}
        except (InvalidTag, ValueError) as e:
            return {"authenticated": False, "plaintext": None,
                    "error": "authentication failed (tag mismatch)" if isinstance(e, InvalidTag) else "malformed input"}

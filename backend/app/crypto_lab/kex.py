"""X25519 key agreement (RFC 7748) + HKDF-SHA-256 (RFC 5869) + Ed25519 signatures (RFC 8032).

The handshake demo mirrors the *shape* of TLS 1.3 (ephemeral ECDHE, transcript-bound key
schedule, signed transcript) for teaching only; production traffic uses real TLS 1.3 (see
security_monitor.tls_lab), never this demo protocol.
"""
from __future__ import annotations

import hashlib
import os

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.crypto_lab.aead import AeadKey, key_id


def _raw(pub) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def hkdf(secret: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def handshake(algorithm: str = "AES-256-GCM", tamper_signature: bool = False,
              mitm_substitute_key: bool = False) -> dict:
    """Client/server ephemeral X25519 + server Ed25519 transcript signature.

    `mitm_substitute_key` simulates an active attacker replacing the server's key share in
    transit; the client detects it because the signature over the transcript no longer
    verifies against the server's (pinned) long-term Ed25519 identity key.
    """
    server_identity = Ed25519PrivateKey.generate()
    pinned_server_pub = server_identity.public_key()
    c_eph, s_eph = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    c_nonce, s_nonce = os.urandom(32), os.urandom(32)
    s_share = _raw(s_eph.public_key())
    transcript = b"CG-DEMO-HS" + c_nonce + _raw(c_eph.public_key()) + s_nonce + s_share
    sig = server_identity.sign(hashlib.sha256(transcript).digest())
    steps = [
        {"step": 1, "actor": "client", "action": "ClientHello: random + X25519 key share",
         "detail": {"client_random": c_nonce.hex()[:16] + "…", "key_share": _raw(c_eph.public_key()).hex()}},
        {"step": 2, "actor": "server", "action": "ServerHello: random + X25519 key share + Ed25519 signature over transcript hash",
         "detail": {"server_random": s_nonce.hex()[:16] + "…", "key_share": s_share.hex(), "signature": sig.hex()[:32] + "…"}},
    ]
    received_share = s_share
    if mitm_substitute_key:
        attacker = X25519PrivateKey.generate()
        received_share = _raw(attacker.public_key())
        steps.append({"step": 2.5, "actor": "attacker (lab)", "action": "Replaces server key share in transit",
                      "detail": {"substituted_share": received_share.hex()}})
    if tamper_signature:
        sig = bytes([sig[0] ^ 1]) + sig[1:]
    client_transcript = b"CG-DEMO-HS" + c_nonce + _raw(c_eph.public_key()) + s_nonce + received_share
    try:
        pinned_server_pub.verify(sig, hashlib.sha256(client_transcript).digest())
        verified = True
    except InvalidSignature:
        verified = False
    steps.append({"step": 3, "actor": "client", "action": "Verify signature with pinned server identity key",
                  "detail": {"verified": verified}})
    if not verified:
        steps.append({"step": 4, "actor": "client", "action": "ABORT handshake (fail closed) — possible MITM / tampering",
                      "detail": {}})
        return {"established": False, "steps": steps, "algorithm": algorithm}
    shared_c = c_eph.exchange(X25519PublicKey.from_public_bytes(received_share))
    shared_s = s_eph.exchange(X25519PublicKey.from_public_bytes(_raw(c_eph.public_key())))
    th = hashlib.sha256(transcript).digest()
    k_c2s = hkdf(shared_c, salt=th, info=b"cellguard demo c2s key")
    k_c2s_srv = hkdf(shared_s, salt=th, info=b"cellguard demo c2s key")
    k_s2c = hkdf(shared_c, salt=th, info=b"cellguard demo s2c key")
    steps.append({"step": 4, "actor": "both", "action": "Derive directional keys: HKDF-SHA-256(shared secret, salt=transcript hash, info=label)",
                  "detail": {"client_c2s_key_id": key_id(k_c2s), "server_c2s_key_id": key_id(k_c2s_srv),
                             "s2c_key_id": key_id(k_s2c), "keys_match": k_c2s == k_c2s_srv}})
    sess = AeadKey(algorithm, k_c2s)
    msg = sess.encrypt(b"lab test message #1", aad=b"seq=1")
    steps.append({"step": 5, "actor": "client", "action": f"Encrypt application data with {algorithm}",
                  "detail": msg})
    rx = AeadKey(algorithm, k_c2s_srv).decrypt(msg["nonce"], msg["ciphertext"], msg["tag"], msg["aad"])
    steps.append({"step": 6, "actor": "server", "action": "Decrypt + verify tag",
                  "detail": {"authenticated": rx["authenticated"],
                             "plaintext": rx["plaintext"].decode() if rx["plaintext"] else None}})
    return {"established": True, "steps": steps, "algorithm": algorithm}


def sign_bytes(priv: Ed25519PrivateKey, data: bytes) -> str:
    return priv.sign(data).hex()


def verify_bytes(pub: Ed25519PublicKey, data: bytes, sig_hex: str) -> bool:
    try:
        pub.verify(bytes.fromhex(sig_hex), data)
        return True
    except (InvalidSignature, ValueError):
        return False

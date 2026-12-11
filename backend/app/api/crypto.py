"""Encryption Center API. Session keys live only in server memory, referenced by key_id;
key bytes, plaintext secrets and passwords are never returned or logged."""
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import viewer
from app.crypto_lab.aead import ALGORITHMS, AeadKey
from app.crypto_lab.kex import handshake, sign_bytes, verify_bytes
from app.crypto_lab.replay import ReplayWindow
from app.services.validation import crypto_kats

router = APIRouter(prefix="/api/crypto", tags=["crypto"])
_KEYS: dict[str, tuple[AeadKey, float]] = {}
_KEY_TTL_S = 3600
_MAX_KEYS = 200


def _gc():
    now = time.time()
    for k in [k for k, (_, t) in _KEYS.items() if now - t > _KEY_TTL_S]:
        del _KEYS[k]
    while len(_KEYS) > _MAX_KEYS:
        del _KEYS[next(iter(_KEYS))]


class KeyIn(BaseModel):
    algorithm: str = Field("AES-256-GCM", pattern="^(AES-256-GCM|ChaCha20-Poly1305)$")


@router.post("/keys")
def new_key(body: KeyIn, _=Depends(viewer)):
    _gc()
    k = AeadKey(body.algorithm)
    _KEYS[k.kid] = (k, time.time())
    return {"key_id": k.kid, "algorithm": k.algorithm, "key_bits": 256, "nonce_bits": 96, "tag_bits": 128,
            "note": "Key material is held server-side in memory only and expires after 1 h."}


class EncIn(BaseModel):
    key_id: str
    plaintext: str = Field(max_length=4096)
    aad: str = Field("", max_length=1024)


@router.post("/encrypt")
def encrypt(body: EncIn, _=Depends(viewer)):
    k = _KEYS.get(body.key_id)
    if not k:
        raise HTTPException(404, "unknown or expired key_id")
    return k[0].encrypt(body.plaintext.encode(), body.aad.encode())


class DecIn(BaseModel):
    key_id: str
    nonce: str = Field(pattern="^[0-9a-fA-F]{24}$")
    ciphertext: str = Field(pattern="^[0-9a-fA-F]*$", max_length=10000)
    tag: str = Field(pattern="^[0-9a-fA-F]{32}$")
    aad: str = Field("", pattern="^[0-9a-fA-F]*$", max_length=2048)


@router.post("/decrypt")
def decrypt(body: DecIn, _=Depends(viewer)):
    k = _KEYS.get(body.key_id)
    if not k:
        raise HTTPException(404, "unknown or expired key_id")
    r = k[0].decrypt(body.nonce, body.ciphertext, body.tag, body.aad)
    if r["plaintext"] is not None:
        r["plaintext"] = r["plaintext"].decode(errors="replace")
    return r


class HsIn(BaseModel):
    algorithm: str = Field("AES-256-GCM", pattern="^(AES-256-GCM|ChaCha20-Poly1305)$")
    mitm: bool = False
    tamper_signature: bool = False


@router.post("/handshake")
def hs(body: HsIn, _=Depends(viewer)):
    return handshake(body.algorithm, body.tamper_signature, body.mitm)


class ReplayIn(BaseModel):
    sequence: list[int] = Field(default_factory=lambda: [1, 2, 3, 3, 5, 4, 70, 4, 6], max_length=200)
    window: int = Field(64, ge=8, le=1024)


@router.post("/replay-test")
def replay(body: ReplayIn, _=Depends(viewer)):
    w = ReplayWindow(size=body.window)
    out = []
    for s in body.sequence:
        ok, why = w.check_and_update(s)
        out.append({"seq": s, "accepted": ok, "reason": why, "highest": w.highest})
    return {"results": out, "mechanism": "RFC 4303-style sliding bitmap window"}


class SignIn(BaseModel):
    message: str = Field(max_length=4096)
    tamper: bool = False


@router.post("/sign-verify")
def sign_verify(body: SignIn, _=Depends(viewer)):
    k = Ed25519PrivateKey.generate()
    sig = sign_bytes(k, body.message.encode())
    msg = body.message + (" (modified)" if body.tamper else "")
    return {"algorithm": "Ed25519 (RFC 8032)", "signature": sig, "verified_message": msg,
            "valid": verify_bytes(k.public_key(), msg.encode(), sig)}


@router.get("/algorithms")
def algorithms(_=Depends(viewer)):
    return {"aead": list(ALGORITHMS), "kex": "X25519", "kdf": "HKDF-SHA-256", "signature": "Ed25519",
            "transport": "TLS 1.3 (see Security Monitor loopback lab)"}


@router.get("/self-test")
def self_test(_=Depends(viewer)):
    return crypto_kats()

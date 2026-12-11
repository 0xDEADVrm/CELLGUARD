import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.crypto_lab.aead import AeadKey
from app.crypto_lab.kex import handshake, hkdf
from app.crypto_lab.replay import ReplayWindow
from app.services.validation import crypto_kats


def test_known_answer_vectors():
    r = crypto_kats()
    assert all(c["passed"] for c in r["checks"]), [c for c in r["checks"] if not c["passed"]]


def test_aes_gcm_nist_tc14():
    ct = AESGCM(bytes(32)).encrypt(bytes(12), bytes(16), None)
    assert ct.hex() == "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919"


@pytest.mark.parametrize("alg", ["AES-256-GCM", "ChaCha20-Poly1305"])
def test_roundtrip_and_fail_closed(alg):
    k = AeadKey(alg)
    m = k.encrypt(b"secret lab message", b"hdr")
    assert k.decrypt(m["nonce"], m["ciphertext"], m["tag"], m["aad"])["plaintext"] == b"secret lab message"
    bad_tag = ("0" if m["tag"][0] != "0" else "1") + m["tag"][1:]
    for args in [(m["nonce"], m["ciphertext"], bad_tag, m["aad"]),
                 (m["nonce"], m["ciphertext"], m["tag"], b"other".hex()),
                 ("00" * 12, m["ciphertext"], m["tag"], m["aad"])]:
        r = k.decrypt(*args)
        assert r["authenticated"] is False and r["plaintext"] is None
    assert AeadKey(alg).decrypt(m["nonce"], m["ciphertext"], m["tag"], m["aad"])["authenticated"] is False


def test_nonce_never_reused_and_key_never_exposed():
    k = AeadKey("AES-256-GCM")
    out = [k.encrypt(b"x") for _ in range(5000)]
    assert len({o["nonce"] for o in out}) == 5000
    assert all(k._key.hex() not in str(o) for o in out[:10])


def test_handshake_detects_mitm_and_tampering():
    assert handshake()["established"]
    assert not handshake(mitm_substitute_key=True)["established"]
    assert not handshake(tamper_signature=True)["established"]


def test_hkdf_rfc5869_case1():
    ikm = bytes.fromhex("0b" * 22)
    salt = bytes.fromhex("000102030405060708090a0b0c")
    info = bytes.fromhex("f0f1f2f3f4f5f6f7f8f9")
    okm = hkdf(ikm, salt, info, 42)
    assert okm.hex() == ("3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
                         "34007208d5b887185865")


def test_replay_window():
    w = ReplayWindow(size=8)
    assert w.check_and_update(1)[0] and w.check_and_update(3)[0]
    assert not w.check_and_update(3)[0]
    assert w.check_and_update(2)[0]
    assert w.check_and_update(20)[0]
    assert not w.check_and_update(5)[0]  # left of window
    assert not w.check_and_update(10, ts=0, now=100)[0]  # stale

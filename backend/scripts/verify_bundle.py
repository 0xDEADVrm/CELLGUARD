#!/usr/bin/env python3
"""Independently verify a CELLGUARD case bundle (ZIP) without the CELLGUARD server.

Checks:
  1. Every line of SHA256SUMS matches the file bytes inside the ZIP.
  2. manifest.sig.ed25519.hex is a valid Ed25519 signature over the canonical JSON
     of manifest.json (sorted keys, separators (',', ':'), non-ASCII escaped as \\uXXXX,
     i.e. Python json.dumps(..., sort_keys=True, separators=(",", ":"))), using the
     included public key.
  3. Each evidence entry's sha256_at_acquisition equals the hash of the bundled file.

Note: the public key travels inside the bundle, so a valid signature proves the
manifest was not altered *after signing by the holder of that key*. Compare the key
fingerprint printed below against the one published by the issuing lab out-of-band.
Usage:  python verify_bundle.py case_bundle.zip
Requires: cryptography
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key


def canonical(obj) -> bytes:
    # Must equal app.core.hashchain.canonical (ensure_ascii=True), which the signer uses.
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str).encode()


def verify(path: str) -> bool:
    ok = True
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        for line in z.read("SHA256SUMS").decode().splitlines():
            if not line.strip():
                continue
            digest, name = line.split("  ", 1)
            if name not in names:
                print(f"MISSING  {name}"); ok = False; continue
            actual = hashlib.sha256(z.read(name)).hexdigest()
            good = actual == digest
            ok &= good
            print(f"{'OK      ' if good else 'MISMATCH'} {name}")
        manifest = json.loads(z.read("manifest.json"))
        sig = bytes.fromhex(z.read("manifest.sig.ed25519.hex").decode().strip())
        pub = load_pem_public_key(z.read("manifest_signing_public_key.pem"))
        raw = pub.public_bytes(Encoding.Raw, PublicFormat.Raw)
        print(f"signing key fingerprint (SHA-256 of raw Ed25519 key): {hashlib.sha256(raw).hexdigest()}")
        try:
            pub.verify(sig, canonical(manifest))
            print("OK       manifest Ed25519 signature")
        except InvalidSignature:
            print("INVALID  manifest Ed25519 signature"); ok = False
        for item in manifest.get("evidence", []):
            data = z.read(item["bundle_path"])
            good = hashlib.sha256(data).hexdigest() == item["sha256_at_acquisition"]
            ok &= good
            print(f"{'OK      ' if good else 'MISMATCH'} {item['evidence_number']} vs acquisition hash")
    print("RESULT:", "VERIFIED (integrity only; not a determination of authenticity or admissibility)" if ok else "FAILED")
    return ok


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(0 if verify(sys.argv[1]) else 1)

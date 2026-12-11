"""Real TLS 1.3 handshakes over the loopback interface (127.0.0.1 only).

A lab server presents a chosen certificate; a strict client (CERT_REQUIRED, hostname check,
TLS 1.3 minimum, trusting only the lab CA) connects. The outcome — success or the exact
verification error — is the telemetry for the MITM/certificate scenarios. Nothing leaves
the host; no third-party traffic is involved.
"""
from __future__ import annotations

import os
import socket
import ssl
import tempfile
import threading
import time

from app.security_monitor.pki import LAB_HOST, Issued


def run_handshake(server_cert: Issued, trust_ca_pem: bytes, client_min_tls13: bool = True,
                  verify: bool = True, timeout: float = 5.0) -> dict:
    with tempfile.TemporaryDirectory() as td:
        cert_pem, key_pem = server_cert.pem()
        cp, kp, cap = (os.path.join(td, n) for n in ("c.pem", "k.pem", "ca.pem"))
        with open(cp, "wb") as f:
            f.write(cert_pem)
        with open(kp, "wb") as f:
            f.write(key_pem)
        os.chmod(kp, 0o600)
        with open(cap, "wb") as f:
            f.write(trust_ca_pem)

        sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        sctx.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            sctx.load_cert_chain(cp, kp)
        except ssl.SSLError as e:  # e.g. OpenSSL security level refuses RSA-1024
            return {"host": LAB_HOST, "established": False, "error": "server_config_rejected",
                    "detail": f"TLS library refused the server certificate/key: {e.reason or e}",
                    "interface": "127.0.0.1 (loopback only)", "handshake_ms": 0.0, "server": {}}
        lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        lsock.bind(("127.0.0.1", 0))
        lsock.listen(1)
        lsock.settimeout(timeout)
        port = lsock.getsockname()[1]
        server_result: dict = {}

        def serve():
            try:
                conn, _ = lsock.accept()
                with sctx.wrap_socket(conn, server_side=True) as s:
                    data = s.recv(64)
                    s.sendall(b"ACK:" + data)
                    server_result["ok"] = True
            except Exception as e:  # noqa: BLE001 - lab telemetry
                server_result["error"] = type(e).__name__

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if client_min_tls13:
            cctx.minimum_version = ssl.TLSVersion.TLSv1_3
        if verify:
            cctx.load_verify_locations(cap)
            cctx.check_hostname = True
            cctx.verify_mode = ssl.CERT_REQUIRED
        else:
            cctx.check_hostname = False
            cctx.verify_mode = ssl.CERT_NONE
        t0 = time.perf_counter()
        result = {"host": LAB_HOST, "port": port, "interface": "127.0.0.1 (loopback only)"}
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout) as raw, \
                    cctx.wrap_socket(raw, server_hostname=LAB_HOST) as tls:
                tls.sendall(b"hello-lab")
                reply = tls.recv(64)
                result.update(established=True, tls_version=tls.version(), cipher=tls.cipher()[0],
                              reply=reply.decode(errors="replace"))
        except ssl.SSLCertVerificationError as e:
            result.update(established=False, error="certificate_verify_failed",
                          verify_message=e.verify_message, verify_code=e.verify_code)
        except (ssl.SSLError, OSError) as e:
            result.update(established=False, error=type(e).__name__, detail=str(e)[:200])
        result["handshake_ms"] = round((time.perf_counter() - t0) * 1e3, 2)
        th.join(timeout)
        lsock.close()
        result["server"] = server_result
        return result

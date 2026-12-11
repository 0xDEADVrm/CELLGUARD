#!/usr/bin/env sh
# Self-signed ECDSA P-256 certificate for LOCAL testing of the TLS 1.3 proxy only.
set -eu
d="$(dirname "$0")/certs"; mkdir -p "$d"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 \
  -keyout "$d/server.key" -out "$d/server.crt" -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
chmod 600 "$d/server.key"
echo "wrote $d/server.crt and server.key (self-signed, 30 days, dev only)"

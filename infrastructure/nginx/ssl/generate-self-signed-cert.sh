#!/bin/sh
# Auto-generates a self-signed TLS 1.2/1.3 certificate for Nginx if external certs are not mounted [OPS-009].
set -eu

SSL_DIR="${1:-/etc/nginx/ssl}"
mkdir -p "$SSL_DIR"

if [ ! -f "$SSL_DIR/server.crt" ] || [ ! -f "$SSL_DIR/server.key" ]; then
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout "$SSL_DIR/server.key" \
        -out "$SSL_DIR/server.crt" \
        -subj "/C=VN/ST=DaNang/L=DaNang/O=AI-Teacher-Copilot/OU=Production/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" >/dev/null 2>&1
    chmod 600 "$SSL_DIR/server.key"
    chmod 644 "$SSL_DIR/server.crt"
fi

#!/bin/bash
# Serves the app over HTTPS on the local network, because iPhones only allow live camera access on secure pages.
# Usage: dev/https.sh   (stop it with Ctrl+C)
set -euo pipefail
cd "$(dirname "$0")/.."

env_bin="${BOOKS_ENV:-$HOME/Downloads/env/books}/bin"
name="$(scutil --get LocalHostName).local"
ip="$(ipconfig getifaddr "$(route -n get default | awk '/interface:/ {print $2}')")"

if ! openssl x509 -in .certs/server.crt -noout -checkend 86400 >/dev/null 2>&1; then
    echo "Creating a certificate for $name and $ip, valid for 60 days."
    mkdir -p .certs
    chmod 700 .certs
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT

    # The authority can only vouch for this Mac, and its key is thrown away right after signing.
    # So trusting it on a phone doesn't let anyone impersonate other sites.
    cat >"$work/openssl.cnf" <<CNF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = Books dev on $name
[authority]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign
subjectKeyIdentifier = hash
nameConstraints = critical, permitted;DNS:$name, permitted;IP:$ip/255.255.255.255
[server]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:$name, IP:$ip
CNF
    openssl req -x509 -newkey rsa:2048 -nodes -days 60 -config "$work/openssl.cnf" -extensions authority \
        -keyout "$work/authority.key" -out .certs/authority.crt 2>/dev/null
    openssl req -newkey rsa:2048 -nodes -config "$work/openssl.cnf" -subj "/CN=$name" \
        -keyout .certs/server.key -out "$work/server.csr" 2>/dev/null
    openssl x509 -req -in "$work/server.csr" -days 60 -CA .certs/authority.crt -CAkey "$work/authority.key" \
        -set_serial "0x$(openssl rand -hex 16)" -extfile "$work/openssl.cnf" -extensions server \
        -out .certs/server.crt 2>/dev/null
    chmod 600 .certs/server.key
    rm -rf "$work"
    trap - EXIT
fi

echo
echo "On the iPhone, on the same Wi-Fi, open:  https://$name:8443"
echo "If that doesn't load, try:               https://$ip:8443"
echo

export BOOKS_DEBUG=1
export BOOKS_ALLOWED_HOSTS="localhost,127.0.0.1,$name,$ip"
exec "$env_bin/gunicorn" --config dev/gunicorn.conf.py books.wsgi

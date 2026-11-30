#!/bin/sh
# Create a private certificate authority (once) and an HTTPS certificate for Shareboard.
# Usage: ./make-cert.sh [output-dir]   Re-run to renew the certificate.
set -eu
umask 077
dir=${1:-"$(dirname "$0")/data/tls"}
host=$(hostname | tr '[:upper:]' '[:lower:]')
ips=$(hostname -I | tr ' ' '\n' | grep -E '^(10|192\.168|100)\.' || true)
mkdir -p "$dir"
cd "$dir"

names="DNS:$host.local,DNS:localhost,IP:127.0.0.1"
# The authority is limited to these names, so it can't vouch for other websites.
limits="permitted;DNS:$host.local,permitted;DNS:localhost,permitted;IP:127.0.0.1/255.255.255.255"
for ip in $ips; do
  names="$names,IP:$ip"
  limits="$limits,permitted;IP:$ip/255.255.255.255"
done

if [ ! -f ca.key ]; then
  cat > ca.cnf <<CNF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = Shareboard CA ($host)
[ext]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical,$limits
CNF
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 -config ca.cnf -keyout ca.key -out ca.crt
fi

cat > server.cnf <<CNF
basicConstraints = CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
authorityKeyIdentifier = keyid
subjectAltName = $names
CNF
openssl req -newkey rsa:2048 -nodes -subj "/CN=$host.local" -keyout server.key -out server.csr
# 825 days is the longest Apple devices accept.
openssl x509 -req -sha256 -days 825 -in server.csr -CA ca.crt -CAkey ca.key \
  -CAcreateserial -extfile server.cnf -out server.crt
openssl verify -CAfile ca.crt server.crt
rm -f server.csr server.cnf ca.cnf
echo "Names: $names"
openssl x509 -in ca.crt -noout -fingerprint -sha256

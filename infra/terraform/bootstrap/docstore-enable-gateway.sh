#!/bin/sh
# Operator step after bootstrap: turn on the repository's Nginx gateway for this
# host's address. It needs a certificate and a password file that the operator
# has already put in place.
# Usage: sudo docstore-enable-gateway <public-IPv4>
set -eu

address=${1-}
share=${DOCSTORE_SHARE:-/usr/local/share/docstore}
certificate=/etc/letsencrypt/live/docstore-ip
available=/etc/nginx/sites-available/document-storage.conf
enabled=/etc/nginx/sites-enabled/document-storage.conf

if ! printf '%s\n' "$address" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}$'; then
  echo "usage: docstore-enable-gateway <public-IPv4>" >&2
  exit 2
fi
for file in "$certificate/fullchain.pem" "$certificate/privkey.pem" /etc/nginx/.htpasswd; do
  [ -s "$file" ] || { echo "missing: $file" >&2; exit 1; }
done

# The committed configuration, unchanged except for the production address.
sed "s/129\.80\.227\.209/$address/g" "$share/document-storage.conf" > "$available"
ln -sfn "$available" "$enabled"
if ! nginx -t; then
  rm -f "$enabled"
  exit 1
fi
systemctl reload nginx

# Renewal applies only to a certificate Certbot issued and manages.
if [ -f /etc/letsencrypt/renewal/docstore-ip.conf ]; then
  install -m 0644 "$share/docstore-certbot" /etc/cron.d/docstore-certbot
  echo "renewal cron installed"
else
  echo "no Certbot renewal record: renewal cron not installed"
fi

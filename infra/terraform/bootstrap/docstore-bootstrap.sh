#!/bin/sh
# First-boot host preparation, run once by cloud-init and safe to repeat.
# Usage: docstore-bootstrap <deploy-user> <swap-size-in-GB>
set -eu

user=$1
swap_gbs=$2
certbot_version=5.10.0
share=${DOCSTORE_SHARE:-/usr/local/share/docstore}
home=$(getent passwd "$user" | cut -d: -f6)
[ -n "$home" ] || { echo "unknown user: $user" >&2; exit 1; }

# Swap: the 1 GB shapes need it.
if [ "$swap_gbs" -gt 0 ] && ! grep -q '^/swapfile ' /etc/fstab; then
  fallocate -l "${swap_gbs}G" /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Directories the release tooling expects. No secret or .env file is created.
install -d -o "$user" -g "$user" -m 0750 "$home/sandbox"
install -d -o root -g root -m 0711 "$home/sandbox/secrets"
install -d -o "$user" -g "$user" -m 0700 "$home/sandbox/.release-state" "$home/.document-storage-m2"
install -d -m 0755 /var/www/acme /etc/letsencrypt/renewal-hooks/deploy
install -m 0755 "$share/reload-nginx.sh" /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh

# Certbot where infra/certbot expects it. No certificate is requested here.
if [ ! -x /opt/certbot/bin/certbot ]; then
  python3 -m venv /opt/certbot
  /opt/certbot/bin/pip install --no-cache-dir "certbot==$certbot_version"
fi

# Host firewall: OCI's Ubuntu images end INPUT with a REJECT, so the gateway
# ports go above it. Port 8000 gets no rule.
for port in 80 443; do
  if iptables -C INPUT -p tcp -m state --state NEW -m tcp --dport "$port" -j ACCEPT 2>/dev/null; then
    continue
  fi
  line=$(iptables -L INPUT -n --line-numbers | awk '$2 == "REJECT" { print $1; exit }')
  if [ -n "$line" ]; then
    iptables -I INPUT "$line" -p tcp -m state --state NEW -m tcp --dport "$port" -j ACCEPT
  else
    iptables -A INPUT -p tcp -m state --state NEW -m tcp --dport "$port" -j ACCEPT
  fi
done
netfilter-persistent save

# Nginx stays on its empty configuration until docstore-enable-gateway runs.
rm -f /etc/nginx/sites-enabled/default
systemctl enable --now docker nginx cron
systemctl reload nginx

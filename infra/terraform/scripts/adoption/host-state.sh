#!/usr/bin/env bash
# Runs ON THE VM (host-check.sh sends it over SSH). Read-only, prints no secret.
# Arguments: application directory, container name, certificate name, cron file.
app=$1
container=$2
certificate=$3
cron_file=$4

echo "booted_at=$(uptime -s)"
echo "commit=$(git -C "$app" rev-parse HEAD)"
echo "local_changes=$(git -C "$app" status --porcelain | wc -l)"
echo "container=$(sudo -n docker inspect -f 'status={{.State.Status}} started={{.State.StartedAt}} restarts={{.RestartCount}} image={{.Image}}' "$container")"
echo "port_8000_listeners=$(ss -ltnH 'sport = :8000' | awk '{print $4}' | tr '\n' ' ')"
echo "local_health=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1:8000/health)"
echo "nginx_config=$(sudo -n nginx -t >/dev/null 2>&1 && echo valid || echo INVALID)"
echo "services=nginx:$(systemctl is-active nginx) cron:$(systemctl is-active cron) docker:$(systemctl is-active docker)"
echo "certificate=$(sudo -n openssl x509 -in "/etc/letsencrypt/live/$certificate/fullchain.pem" -noout -enddate)"
echo "renewal_cron_file=$(test -f "$cron_file" && echo present || echo MISSING)"
echo "disk_root=$(df -h --output=used,avail / | tail -1 | xargs)"
echo "memory=$(free -m | awk '/^Mem:/ {print "used=" $3 "M available=" $7 "M"}')"

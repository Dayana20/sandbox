# Stage 4b: uploads through a THROWAWAY Nginx on loopback ports 18080/18443, built from the release's own gateway
# config, in front of the loopback-only override stack. The system Nginx stays stopped; nothing is exposed.
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u
. ~/capacity/common.sh
d=/tmp/lt/ngx; U=$R/uploads-nginx.txt
# The address the gateway certificate names: the test certificate is for this host's own address, so it is read from there.
PUB=$(sudo openssl x509 -in /etc/letsencrypt/live/docstore-ip/fullchain.pem -noout -ext subjectAltName < /dev/null |
  sed -n 's/.*IP Address:\([0-9][0-9.]*\).*/\1/p' | head -n 1)
case "$PUB" in [0-9]*.[0-9]*.[0-9]*.[0-9]*) ;; *) echo "no address in the gateway certificate" >&2; exit 2;; esac
note() { echo "$*" | tee -a $U; }
rm -rf $d; mkdir -p $d/tmp
python3 - <<'PY'
t = open("/etc/nginx/sites-available/document-storage.conf").read()
for old, new in [("listen 80;", "listen 127.0.0.1:18080;"), ("listen 443 ssl;", "listen 127.0.0.1:18443 ssl;"),
                 ("/var/log/nginx/access.log", "/tmp/lt/ngx/access.log"), ("/var/log/nginx/error.log", "/tmp/lt/ngx/error.log")]:
    assert old in t, old
    t = t.replace(old, new)
open("/tmp/lt/ngx/site.conf", "w").write(t)
open("/tmp/lt/ngx/nginx.conf", "w").write("""user www-data;
pid /tmp/lt/ngx/nginx.pid;
error_log /tmp/lt/ngx/error.log error;
events { worker_connections 128; }
http {
    include /etc/nginx/mime.types;
    client_body_temp_path /tmp/lt/ngx/tmp/body; proxy_temp_path /tmp/lt/ngx/tmp/proxy;
    fastcgi_temp_path /tmp/lt/ngx/tmp/f; uwsgi_temp_path /tmp/lt/ngx/tmp/u; scgi_temp_path /tmp/lt/ngx/tmp/s;
    include /tmp/lt/ngx/site.conf;
}
""")
PY
sudo chown -R www-data:www-data $d/tmp; sudo nginx -t -p $d -c $d/nginx.conf 2>&1 | tail -2
sudo nohup nginx -p $d -c $d/nginx.conf -g 'daemon off;' > $d/out.log 2>&1 < /dev/null &
sleep 2; sudo ss -ltn | awk '/:1808|:1844/{print "listening", $4}'
cd /tmp/lt
rm -f rand150 f150 f151 f151p1 f150p1
truncate -s 150M f150; truncate -s 151M f151; truncate -s 158334977 f151p1   # 151 MiB exactly, and 151 MiB + 1 byte
truncate -s 157286401 f150p1                                                 # 150 MiB + 1 byte
user=rehearsal; pw=$(cat ~/rehearsal/gateway-password)
g() { # curl with the login read from stdin config, certificate verified against the installed certificate
  printf 'user = "%s:%s"\n' "$user" "$pw" | curl -s --max-time 300 --config - --cacert /etc/letsencrypt/live/docstore-ip/fullchain.pem \
    --connect-to $PUB:18443:127.0.0.1:18443 "$@"; }
sudo chmod 644 /etc/letsencrypt/live/docstore-ip/fullchain.pem 2>/dev/null
B=https://$PUB:18443
note "== through the throwaway gateway ($(date -u +%T))"
note "no login /health/provider: $(curl -s -o /dev/null -w '%{http_code}' --max-time 20 --cacert /etc/letsencrypt/live/docstore-ip/fullchain.pem --connect-to $PUB:18443:127.0.0.1:18443 $B/health/provider)"
note "public /health: $(curl -s -o /dev/null -w '%{http_code}' --max-time 20 --cacert /etc/letsencrypt/live/docstore-ip/fullchain.pem --connect-to $PUB:18443:127.0.0.1:18443 $B/health)"
for s in 150p1 151 151p1; do
  [ -e $R/ABORT ] && { note "ABORT: $(cat $R/ABORT)"; break; }
  mark ng-$s-start; out=$(g -o /tmp/lt/ngresp -w "%{http_code} %{time_total} %{size_upload}" -F "path=/ng/$s.bin" -F "file=@/tmp/lt/f$s" $B/files); mark ng-$s-end
  note "via gateway size=$s result[http time_s bytes]=$out body=$(head -c 110 /tmp/lt/ngresp | tr -d '\n')"
  g -o /dev/null -X DELETE "$B/files?path=/ng/$s.bin" >/dev/null; sleep 6
done
for s in 150; do
  [ -e $R/ABORT ] && break
  mark ng-$s-start; out=$(g -o /tmp/lt/ngresp -w "%{http_code} %{time_total} %{size_upload}" -F "path=/ng/$s.bin" -F "file=@/tmp/lt/f$s" $B/files); mark ng-$s-end
  note "via gateway size=$s result[http time_s bytes]=$out"
  g -o /dev/null -X DELETE "$B/files?path=/ng/$s.bin" >/dev/null; sleep 8
done
[ -e $R/ABORT ] || {
  mark ng-c2-start
  for i in 1 2; do ( g -o /tmp/lt/ngc$i -w "%{http_code} %{time_total}" -F "path=/ng/c$i.bin" -F "file=@/tmp/lt/f150" $B/files > /tmp/lt/ngc$i.out ) & sleep 0.5; done; wait
  mark ng-c2-end
  for i in 1 2; do note "via gateway concurrent=2 #$i result[http time_s]=$(cat /tmp/lt/ngc$i.out)"; g -o /dev/null -X DELETE "$B/files?path=/ng/c$i.bin" >/dev/null; done; sleep 8
}
note "nginx temp body files left: $(sudo find $d/tmp/body -type f 2>/dev/null | wc -l); error log lines: $(wc -l < $d/error.log)"
sudo kill $(cat $d/nginx.pid) 2>/dev/null; sleep 1; unset pw
note "throwaway nginx stopped; listening: $(sudo ss -ltn | awk '/:1808|:1844/{print $4}' | tr '\n' ' ')"
note "done $(date -u +%T) abort=$( [ -e $R/ABORT ] && cat $R/ABORT || echo none)"

# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
set -u
. ~/capacity/common.sh
rm -f /tmp/lt/stop-sampling
sudo nohup /tmp/lt/sampler.sh $R/samples.txt > /dev/null 2>&1 < /dev/null &
sleep 3
mark baseline-start
{ echo "== at start"; ready; snap; } > $R/baseline.txt
sleep 150
{ echo "== at 150 s"; ready; snap; } >> $R/baseline.txt
sleep 147
mark baseline-end
{ echo "== at end"; ready; snap; echo "== host"; free -m; swapon --show; df -h /; uptime; head -1 /proc/stat; } >> $R/baseline.txt
echo done > $R/baseline.done

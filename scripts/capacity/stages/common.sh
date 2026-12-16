# sourced on the VM
# Disposable VM only. This host's name is "dsam2lab"; production's is not, and these scripts stop a load generator
# and read container internals, so they refuse to run anywhere else.
case "$(hostname)" in dsam2lab*) ;; *) echo "refusing: this is not the disposable VM" >&2; exit 2;; esac
R=~/capacity/run1
mark() { echo "$(date +%s.%N) $*" >> $R/marks.txt; }
ready() { echo "api=$(curl -s -m 5 http://127.0.0.1:8000/health/ready) agent=$(curl -s -m 5 http://127.0.0.1:8001/health/ready)"; }
snap() { sudo docker stats --no-stream --format '{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}} pids={{.PIDs}} net={{.NetIO}} blk={{.BlockIO}}'; }

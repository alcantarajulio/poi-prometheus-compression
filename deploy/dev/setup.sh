#!/bin/sh
# Runs on the VM as root (push.sh calls it). Installs the official releases of
# Prometheus 2.45.0 (instance A) and 3.16.0 (instance B and the monitor), the
# fork with the ALP selector (instance C), all listening on 127.0.0.1 only.
set -eu
cd /opt/poi
fetch() { # version dir
  [ -x "$2/prometheus" ] && return 0
  base="https://github.com/prometheus/prometheus/releases/download/v$1"
  curl -fsSLO "$base/prometheus-$1.linux-amd64.tar.gz"
  curl -fsSL -o "sha256sums-$1.txt" "$base/sha256sums.txt"
  grep " prometheus-$1.linux-amd64.tar.gz\$" "sha256sums-$1.txt" | sha256sum -c -
  tar xzf "prometheus-$1.linux-amd64.tar.gz"
  install -d "$2"
  install -m 0755 "prometheus-$1.linux-amd64/prometheus" "prometheus-$1.linux-amd64/promtool" "$2/"
  rm -rf "prometheus-$1.linux-amd64" "prometheus-$1.linux-amd64.tar.gz" "sha256sums-$1.txt"
}
fetch 2.45.0 v245
fetch 3.16.0 v316
chmod 0755 alp/prometheus alp/promtool bin/rwreplay bin/alpreplay bin/alprewrite
v245/promtool check config dev/dev-v245.yml
v316/promtool check config dev/dev.yml
v316/promtool check config dev/monitor.yml
for i in v245 v316 alp monitor; do install -d -o prometheus -g prometheus "/var/lib/prometheus-dev/$i"; done
install -m 0644 dev/prometheus-v245.service dev/prometheus-v316.service dev/prometheus-alp.service dev/prometheus-monitor.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now prometheus-v245 prometheus-v316 prometheus-alp prometheus-monitor
sleep 3
for p in 9090 9091 9092 9093; do printf '%s ' "$p"; curl -s "127.0.0.1:$p/api/v1/status/buildinfo" | jq -c '.data | {version, revision}'; done

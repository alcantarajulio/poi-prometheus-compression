#!/bin/sh
# Builds the fork and the tools for linux/amd64, copies them with the dev
# configs and the collector to the VM, and installs the dev servers there.
# Usage (from projeto-final/, with the VPN on): deploy/dev/push.sh <VM IP>
set -eu
VM=${1:?usage: push.sh <VM IP>}
KEY=${KEY:-$HOME/.ssh/id_ed25519}
FORK=${FORK:-$HOME/Documents/26.2/poi-disciplina/prometheus}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DIST=$ROOT/deploy/dev/dist
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new"

mkdir -p "$DIST/alp" "$DIST/bin"
V=github.com/prometheus/common/version
STAMP="-X $V.Version=3.16.0+alp -X $V.Revision=$(git -C "$FORK" rev-parse HEAD) -X $V.Branch=$(git -C "$FORK" branch --show-current)"
(cd "$FORK" &&
  GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags="-s -w $STAMP" -o "$DIST/alp/prometheus" ./cmd/prometheus &&
  GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags="-s -w" -o "$DIST/alp/promtool" ./cmd/promtool &&
  GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags="-s -w" -o "$DIST/bin/rwreplay" ./cmd/rwreplay &&
  GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags="-s -w" -o "$DIST/bin/alpreplay" ./cmd/alpreplay &&
  GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -ldflags="-s -w" -o "$DIST/bin/alprewrite" ./cmd/alprewrite)

rsync -az -e "$SSH" "$DIST/alp" "$DIST/bin" ubuntu@"$VM":/opt/poi/
rsync -az -e "$SSH" --exclude dist --exclude push.sh "$ROOT/deploy/dev/" ubuntu@"$VM":/opt/poi/dev/
rsync -az -e "$SSH" "$ROOT/scripts/collect.py" ubuntu@"$VM":/opt/poi/
$SSH ubuntu@"$VM" 'sudo sh /opt/poi/dev/setup.sh'

#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
IMAGE=waagd-editor:pre-442cd1f
SDK_DIGEST=sha256:70b8dbd23f8d27a206f43f9828fdebc87289e50d56dc55177354c9270d764026
DISCOVERY_DIGEST=sha256:dfc48e20b08ae34c3bbd933a64563e424c5b5ddc02e283845277a4658e23fee7
# Fail closed unless the expected cache entries are already present; never pull.
docker image inspect waagd-discovery:pre-442cd1f --format '{{.Id}}' | grep -Fx "$DISCOVERY_DIGEST" >/dev/null
docker image inspect "ghcr.io/openclaw/openclaw@$SDK_DIGEST" --format '{{.Id}}' | grep -Fx "$SDK_DIGEST" >/dev/null
DOCKER_BUILDKIT=1 docker build --pull=false --network=none --build-arg DISCOVERY_IMAGE=waagd-discovery:pre-442cd1f -t "$IMAGE" ops/preflight
# Read-only checks only: no agent invocation, no host mounts/env/credentials.
docker run --rm --pull=never --network=none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=128m --cap-drop ALL --security-opt no-new-privileges --entrypoint sh "$IMAGE" -ec '
  test "$(id -u)" -ne 0
  test -x /usr/local/bin/openclaw
  test -x /usr/local/bin/node
  test "$(readlink /usr/local/bin/openclaw)" = /opt/openclaw/openclaw.mjs
  node --version
  openclaw --help >/dev/null
  openclaw config validate --json
  openclaw agent --help > /tmp/agent-help
  grep -q -- "--session-key" /tmp/agent-help
  grep -q -- "--message-file" /tmp/agent-help
  python -c "import waagd_discovery; import waagd_discovery.local_editorial; import waagd_discovery.editorial.gateway_adapter"
  echo "offline editor package checks passed"
'

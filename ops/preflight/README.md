# From the Discovery repository root; requires the two pinned images cached locally.
bash ops/preflight/check-editor.sh

The script builds `waagd-editor:pre-442cd1f` using the cached Discovery image
pinned by its local digest and the cached OpenClaw SDK image pinned by digest in
`Dockerfile`. It does not pull, use the network, mount host state, or pass host
environment variables. Runtime checks are read-only, nonroot, and use only a
fresh temporary filesystem. It validates the tool-free editor config, Node,
OpenClaw CLI help/config validation, the required `agent --help` flags, and
Discovery Python imports including `gateway_adapter`. It makes no agent, gateway,
scheduler, or publication call. It does not change the existing `check-sdk.sh`
Site-hook validation. Rebuild on another architecture only when both corresponding
image architectures are locally available; this checkout's observed cached
Discovery image is linux/arm64, so AMD64 is unverified.

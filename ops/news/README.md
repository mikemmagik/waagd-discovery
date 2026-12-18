# Isolated local scheduled RSS trial

This stack is separate from the default Compose project and contains only the
`collector` scheduler. It selects the two feeds explicitly authorized for this
local test, reads filtering/backup policy from read-only project config, stores
SQLite state and candidate-v2 handoff in separate named volumes, and has no
restart policy, gateway, site, host export path, or Docker socket.

Run from the repository root with a fresh project name:

```sh
docker compose -p waagdnewsprobe -f compose.news.yaml config --quiet
docker compose -p waagdnewsprobe -f compose.news.yaml up -d --pull never
docker compose -p waagdnewsprobe -f compose.news.yaml logs --no-color collector
```

The 10-second interval exists only to make this isolated exercise bounded; do
not apply it to an operator scheduler. The container runs nonroot with a
read-only root filesystem, dropped capabilities, no-new-privileges and bounded
resources. `WAAGD_LOCAL_DISCOVERY_IMAGE` may select another already-local image;
Compose always uses `pull_policy: never`.

After verifying successful scheduled runs and the export, stop only this project
without removing its volumes:

```sh
docker compose -p waagdnewsprobe -f compose.news.yaml stop collector
```

Do not use `down -v`; retain the named volumes for inspection. Do not publish,
forward or otherwise write the candidate handoff externally. Feed contents are
untrusted input. RSS clients may follow redirects subject to application
limits; validate actual request destinations before treating network exercise
as within the authorization.

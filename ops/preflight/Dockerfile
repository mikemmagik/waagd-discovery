ARG DISCOVERY_IMAGE=waagd-discovery:pre-442cd1f
FROM ${DISCOVERY_IMAGE} AS discovery
FROM ghcr.io/openclaw/openclaw@sha256:70b8dbd23f8d27a206f43f9828fdebc87289e50d56dc55177354c9270d764026 AS openclaw
FROM discovery
USER root
COPY --from=openclaw /usr/local/bin/node /usr/local/bin/node
COPY --from=openclaw /app /opt/openclaw
RUN ln -s /opt/openclaw/openclaw.mjs /usr/local/bin/openclaw
COPY --chown=10001:10001 editor.json /opt/waagd-editor/editor.json
ENV HOME=/tmp \
    OPENCLAW_STATE_DIR=/tmp/openclaw-state \
    OPENCLAW_CONFIG_PATH=/opt/waagd-editor/editor.json
USER 10001:10001
WORKDIR /app

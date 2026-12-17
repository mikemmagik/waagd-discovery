FROM node:24-bookworm
ENV ASTRO_TELEMETRY_DISABLED=1 WRANGLER_SEND_METRICS=false CI=true
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=https://registry.npmjs.org && mkdir /state && chown 10001:10001 /state /app
COPY astro.config.mjs tsconfig.json ./
COPY src ./src
COPY public ./public
COPY worker ./worker
COPY db/migrations ./db/migrations
COPY shared ./shared
COPY automation/discovery/satire.ts ./automation/discovery/satire.ts
COPY paired ./paired
RUN npm run build:frontend
ENV HOME=/tmp
USER 10001:10001
CMD ["node", "paired/local.mjs"]

FROM node:22-bookworm-slim
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
WORKDIR /work/video
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund && \
    apt-get update && apt-get install -y --no-install-recommends ca-certificates libnss3-tools && \
    npx --no-install playwright install --with-deps firefox && \
    chmod -R a+rX /opt/pw-browsers && rm -rf /var/lib/apt/lists/*
COPY players.mjs ./
USER node
ENTRYPOINT ["node", "/work/video/players.mjs"]

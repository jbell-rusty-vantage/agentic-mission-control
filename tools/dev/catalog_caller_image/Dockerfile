FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
RUN npm install --global @openai/codex@0.172.0 && codex --version
USER node
WORKDIR /home/node
ENTRYPOINT ["codex"]

FROM node:22-bookworm-slim
ARG CODEX_VERSION=0.180.0
RUN apt-get update && apt-get install -y --no-install-recommends python3 qrencode ca-certificates git tini \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g "@openai/codex@${CODEX_VERSION}" \
    && codex --version \
    && install -d -o node -g node -m 0700 /home/node/.opencode-legacy-codex /home/node/opencode-legacy-workspace /home/node/.opencode-legacy-pairing
WORKDIR /opt/opencode-legacy
COPY bridge/ ./bridge/
RUN chmod -R a+rX /opt/opencode-legacy/bridge
USER node
ENV PYTHONUNBUFFERED=1 HOME=/home/node
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8080/healthz", timeout=3).close()'
ENTRYPOINT ["/usr/bin/tini","--"]
CMD ["python3","/opt/opencode-legacy/bridge/remote_gateway.py"]

FROM tailscale/tailscale:v1.106.6 AS ts
RUN mkdir /export && cp -L "$(command -v tailscale)" "$(command -v tailscaled)" /export/
FROM ghcr.io/esphome/esphome:2026.12.2
USER root
HEALTHCHECK NONE
COPY --from=ts /export/ /usr/local/bin/
WORKDIR /app
COPY command.py remote.py session.py app.py cache_keys.py common.py dashboard.py receiver.py compiler.py transfer.py smoke.py index.html ./
COPY repo_template.py repo-assets.zip config.yaml DOCS.md Dockerfile ./
COPY translations/de.yaml translations/en.yaml ./translations/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN python3 -c "import aiohttp, app, receiver, compiler, repo_template; repo_template.download()" && command -v esphome-device-builder && tailscale version
ENTRYPOINT ["python3", "/app/app.py"]
CMD []

FROM ghcr.io/esphome/esphome:2026.12.2
USER root
HEALTHCHECK NONE
WORKDIR /app
COPY history.py cache_overview.py settings.py github_api.py exchange.py command.py remote.py session.py app.py cache_keys.py common.py dashboard.py receiver.py compiler.py transfer.py smoke.py index.html ui.css ui.js ./
COPY repo_template.py repo-assets.zip config.yaml DOCS.md Dockerfile ./
COPY translations/de.yaml translations/en.yaml ./translations/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN python3 -c "import aiohttp, app, receiver, compiler, repo_template; repo_template.download()" && command -v esphome-device-builder
ENTRYPOINT ["python3", "/app/app.py"]
CMD []

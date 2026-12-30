FROM ghcr.io/esphome/esphome:2026.12.3
USER root
# Supervisor waits for a health event even when Docker's test is NONE.
HEALTHCHECK --start-period=20s --interval=30s --timeout=5s CMD ["python3", "/app/healthcheck.py"]
WORKDIR /app
COPY history.py cache_overview.py settings.py github_api.py exchange.py command.py remote.py session.py app.py cache_keys.py common.py dashboard.py receiver.py compiler.py transfer.py healthcheck.py smoke.py index.html ui.css ui.js ./
COPY repo_template.py repo-assets.zip config.yaml DOCS.md Dockerfile apparmor.txt ./
COPY translations/en.yaml ./translations/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN python3 -c "import aiohttp, app, receiver, compiler, repo_template; repo_template.download()" && command -v esphome-device-builder
ENTRYPOINT ["python3", "/app/app.py"]
CMD []

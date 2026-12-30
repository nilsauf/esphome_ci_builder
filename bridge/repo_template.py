"""Build the downloadable repository from a fixed list of release files only."""
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ASSETS = "repo-assets.zip"
# These sources sit outside the Home Assistant Docker build context. Refresh
# the seed with "python3 bridge/repo_template.py" when publishing a release.
PROJECT = (
    ".github/dependabot.yml",
    ".github/workflows/esphome-remote.yml",
    ".github/workflows/tests.yml",
    ".github/workflows/update-esphome.yml",
    ".github/scripts/update_esphome.py",
    ".github/actions/build/action.yml",
    ".github/actions/remote/action.yml",
    ".github/actions/remote/main.cjs",
    ".github/actions/remote/cache.cjs",
    ".gitignore", "runner.py", "build_cache.py", "README.md", "AGENTS.md", "LICENSE",
    "examples/probe.yaml",
    "tests/cache_action.cjs", "tests/cache_keys.json", "tests/ui.cjs", "tests/test_adapter.py",
    "tests/test_automation.py", "tests/test_bridge.py", "tests/test_builder.py", "tests/test_cache.py",
    "tests/test_monitor.py", "tests/test_settings.py", "tests/test_session.py", "tests/test_yaml_cache.py",
    "tests/test_template.py", "tests/test_update_esphome.py",
)
# These files come directly from the installed add-on image. Avoid directory
# scans and never read /data, /config, the environment or request parameters.
ADDON = (
    "history.py", "cache_overview.py", "settings.py", "github_api.py", "exchange.py", "command.py", "remote.py", "session.py",
    "app.py", "common.py", "cache_keys.py", "compiler.py", "dashboard.py", "healthcheck.py",
    "receiver.py", "smoke.py", "transfer.py", "index.html", "ui.css", "ui.js", "repo_template.py",
    "config.yaml", "DOCS.md", "Dockerfile", "apparmor.txt",
    "translations/en.yaml", ASSETS,
)


def include(archive, base, names, prefix=""):
    for name in names:
        source = base / name
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"Missing or redirected release file: {name}")
        info = ZipInfo(prefix + name)
        info.external_attr = 0o100644 << 16
        content = source.read_bytes()
        if name == "config.yaml":
            # Local installations must build the downloaded sources.
            content = b"".join(line for line in content.splitlines(keepends=True)
                               if not line.startswith(b"image:"))
        archive.writestr(info, content, compress_type=ZIP_DEFLATED)


def seed():
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        include(archive, HERE.parent, PROJECT)
    return result.getvalue()


def download():
    # Include the seed itself so an add-on built from this download can
    # serve the same template again. No recursive full-repository archives.
    asset = HERE / ASSETS
    if asset.is_symlink():
        raise ValueError("Redirected repository template")
    result = BytesIO(asset.read_bytes())
    try:
        with ZipFile(result, "r") as archive:
            if archive.namelist() != list(PROJECT) or archive.testzip() is not None:
                raise ValueError("Invalid repository template")
    except BadZipFile as exc:
        raise ValueError("Damaged repository template") from exc
    with ZipFile(result, "a") as archive:
        include(archive, HERE, ADDON, "bridge/")
    return result.getvalue()


if __name__ == "__main__":
    (HERE / ASSETS).write_bytes(seed())

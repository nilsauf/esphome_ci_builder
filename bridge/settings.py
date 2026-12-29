"""One configuration boundary. Only BuildOptions may enter an encrypted project."""
from dataclasses import asdict, dataclass, field, fields
import re

if __package__:
    from .common import LOCAL, Problem
else:
    from common import LOCAL, Problem

INGRESS_PORT = 18099


def integer(name, value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Problem(f"{name} muss eine ganze Zahl zwischen {low} und {high} sein.")


@dataclass(frozen=True)
class BuildOptions:
    """The runner independently validates the exact same bounded settings."""
    build_timeout_minutes: int = 25
    log_interval_seconds: int = 12
    compile_process_limit: int = 0
    cache_mode: str = "all"
    ccache_size_mb: int = 512

    def __post_init__(self):
        integer("build_timeout_minutes", self.build_timeout_minutes, 5, 60)
        integer("log_interval_seconds", self.log_interval_seconds, 10, 60)
        integer("compile_process_limit", self.compile_process_limit, 0, 16)
        integer("ccache_size_mb", self.ccache_size_mb, 64, 2048)
        if self.cache_mode not in ("all", "tools", "objects"):
            raise Problem("cache_mode muss all, tools oder objects sein.")

    def payload(self):
        return asdict(self)

    @classmethod
    def from_payload(cls, data):
        if not isinstance(data, dict) or set(data) != {f.name for f in fields(cls)}:
            raise Problem("Unvollständige oder unbekannte Build-Optionen.")
        return cls(**data)

    @property
    def transfer_seconds(self):
        return (self.build_timeout_minutes + 5) * 60

    @property
    def job_minutes(self):
        return self.build_timeout_minutes + 20


@dataclass(frozen=True)
class Settings:
    repository: str = ""
    github_token: str = field(default="", repr=False)
    workflow_file: str = "esphome-remote.yml"
    listen_lan: bool = True
    build_port: int = LOCAL
    direct_build_enabled: bool = True
    esphome_slug: str = "5c53de3b_esphome"
    cache_enabled: bool = True
    runner_start_timeout_minutes: int = 10
    poll_interval_seconds: int = 5
    build: BuildOptions = BuildOptions()

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise Problem("Add-on-Konfiguration prüfen.")
        # Supervisor may keep obsolete keys from a previous installation.
        local = {f.name: raw[f.name] for f in fields(cls) if f.name != "build" and f.name in raw}
        for key in ("github_token", "repository"):
            if local.get(key) is None:
                local[key] = ""
            if not isinstance(local[key], str):
                raise Problem(f"{key} muss Text sein.")
        build = BuildOptions(**{f.name: raw[f.name] for f in fields(BuildOptions) if f.name in raw})
        return cls(**local, build=build)

    def __post_init__(self):
        for name in ("listen_lan", "direct_build_enabled", "cache_enabled"):
            if type(getattr(self, name)) is not bool:
                raise Problem(f"{name} muss aktiviert oder deaktiviert sein.")
        integer("build_port", self.build_port, 1024, 65535)
        if self.build_port == INGRESS_PORT:
            raise Problem(f"build_port {INGRESS_PORT} ist für die Weboberfläche reserviert.")
        integer("runner_start_timeout_minutes", self.runner_start_timeout_minutes, 1, 30)
        integer("poll_interval_seconds", self.poll_interval_seconds, 3, 30)
        if not isinstance(self.workflow_file, str) or not re.fullmatch(
                r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}\.ya?ml", self.workflow_file):
            raise Problem("workflow_file muss ein Dateiname mit .yml oder .yaml ohne Pfad sein.")
        if not isinstance(self.esphome_slug, str) or not re.fullmatch(r"[a-z0-9_]+", self.esphome_slug):
            raise Problem("esphome_slug darf nur kleine Buchstaben, Ziffern und Unterstriche enthalten.")

    def public(self):
        """Explicit allowlist for the local status page, never serialize all settings."""
        return dict(build_port=self.build_port, workflow_file=self.workflow_file,
                    esphome_slug=self.esphome_slug,
                    direct_build_enabled=self.direct_build_enabled, cache_enabled=self.cache_enabled,
                    runner_start_timeout_minutes=self.runner_start_timeout_minutes,
                    poll_interval_seconds=self.poll_interval_seconds, **self.build.payload())

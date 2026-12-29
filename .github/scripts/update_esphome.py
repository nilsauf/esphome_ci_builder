"""Update the pinned ESPHome image and both guides from the repository root."""
from pathlib import Path
import re
import sys

IMAGE = "ghcr.io/esphome/esphome:"
DOCKERFILE = Path("bridge/Dockerfile")


def version(tag):
    if not re.fullmatch(r"[0-9]{4}\.([1-9]|1[0-2])\.(0|[1-9][0-9]*)", tag):
        raise ValueError("Expected a stable ESPHome release tag in YYYY.M.P format.")
    return tuple(map(int, tag.split(".")))


def update(tag):
    dockerfile = DOCKERFILE.read_text()
    if not dockerfile.startswith("FROM " + IMAGE):
        raise ValueError("Expected the ESPHome base image on the first line of bridge/Dockerfile.")
    current = dockerfile.splitlines()[0].removeprefix("FROM " + IMAGE)
    if version(tag) <= version(current):
        print(f"ESPHome {current} is already at or ahead of {tag}.")
        return

    # Validate every reference before writing any files.
    changes = {DOCKERFILE: dockerfile.replace("FROM " + IMAGE + current, "FROM " + IMAGE + tag, 1)}
    for path, pattern in (
        (Path("bridge/remote.py"), 'IMAGE = "{}"'),
        (Path("README.md"), "`{}`"),
        (Path("bridge/DOCS.md"), "`{}`"),
    ):
        text = path.read_text()
        old = pattern.format(IMAGE + current)
        if text.count(old) != 1:
            raise ValueError(f"Expected exactly one reference to {old} in {path}.")
        changes[path] = text.replace(old, pattern.format(IMAGE + tag))

    for path, text in changes.items():
        path.write_text(text)
    print(f"Updated ESPHome from {current} to {tag}.")


if __name__ == "__main__":
    update(sys.argv[1])

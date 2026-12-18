#!/usr/bin/env -S uv run --script

# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///

"""
Print a Markdown summary of the uncommitted dependency updates, compared to a
git ref (HEAD by default). Used for the body of the update dependencies PR.
"""

from __future__ import annotations

import argparse
import configparser
import json
import re
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

RESOURCES = "cibuildwheel/resources"
PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)", re.MULTILINE)


@dataclass(frozen=True)
class Key:
    name: str  # shown in the summary
    detail: str = ""  # keeps entries with the same name apart


@dataclass(frozen=True)
class Change:
    old: str | None
    new: str | None

    def fmt(self) -> str:
        if self.old is None:
            return f"added `{self.new}`"
        if self.new is None:
            return f"removed `{self.old}`"
        return f"`{self.old}` → `{self.new}`"

    def __lt__(self, other: Change) -> bool:
        return self._order() < other._order()

    def _order(self) -> tuple[bool, str, bool, str]:
        # None goes last
        return (self.old is None, self.old or "", self.new is None, self.new or "")


Parsed = dict[Key, str]
Changes = dict[str, set[Change]]


def read_old(ref: str, path: str) -> str | None:
    result = subprocess.run(
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else None


def read_new(path: str) -> str | None:
    p = Path(path)
    return p.read_text(encoding="utf-8") if p.exists() else None


def changed_files(ref: str) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", ref], capture_output=True, text=True, check=True
    ).stdout
    return out.splitlines()


def compare(changes: Changes, old: Parsed, new: Parsed) -> None:
    for key in old.keys() | new.keys():
        if old.get(key) != new.get(key):
            changes.setdefault(key.name, set()).add(Change(old.get(key), new.get(key)))


def fmt_changes(changes: Changes) -> list[str]:
    return [
        f"- {name}: {', '.join(c.fmt() for c in sorted(found))}"
        for name, found in sorted(changes.items())
    ]


def group_by_change(changes: Changes) -> list[str]:
    """Collapse many keys with the same change into one line."""
    grouped: dict[Change, list[str]] = {}
    for name, found in changes.items():
        for change in found:
            grouped.setdefault(change, []).append(name)
    lines = [(", ".join(sorted(names)), change.fmt()) for change, names in grouped.items()]
    return [f"- {names}: {text}" for names, text in sorted(lines)]


def parse_pins(text: str) -> Parsed:
    return {Key(name.lower().replace("_", "-")): ver for name, ver in PIN_RE.findall(text)}


def parse_build_platforms(text: str) -> Parsed:
    data = tomllib.loads(text)
    result = {}
    for platform, info in data.items():
        for config in info["python_configurations"]:
            url = config.get("url")
            value = url.rsplit("/", 1)[-1] if url else config["version"]
            result[Key(platform, config["identifier"])] = value
    return result


def parse_docker(text: str) -> Parsed:
    parser = configparser.ConfigParser()
    parser.read_string(text)
    result = {}
    for section in parser.sections():
        for image, value in parser.items(section):
            result[Key(image, section)] = value.partition("#")[2].strip()
    return result


def parse_virtualenv(text: str) -> Parsed:
    return {Key(k): v["version"] for k, v in tomllib.loads(text).items()}


def parse_nodejs(text: str) -> Parsed:
    return {Key(k): v for k, v in tomllib.loads(text).items() if k != "url"}


def parse_standalone(text: str) -> Parsed:
    return {Key("python-build-standalone"): json.loads(text)["releases"][0]["tag"]}


def section(
    title: str,
    paths: Iterable[str],
    parse: Callable[[str], Parsed],
    ref: str,
    fmt: Callable[[Changes], list[str]] = group_by_change,
) -> list[str]:
    changes: Changes = {}
    try:
        for path in paths:
            old, new = read_old(ref, path), read_new(path)
            compare(changes, parse(old) if old else {}, parse(new) if new else {})
    except Exception as exc:  # noqa: BLE001
        # A summary failure must not stop the update PR
        return [f"### {title}", "", f"Summary failed: `{type(exc).__name__}: {exc}`", ""]
    if not changes:
        return []
    return [f"### {title}", "", *fmt(changes), ""]


def summarize(ref: str) -> str:
    files = changed_files(ref)
    constraints = [
        f
        for f in files
        if f == ".github/action-constraints.txt"
        or (f.startswith(f"{RESOURCES}/constraints") and f.endswith(".txt"))
    ]
    specific = {
        f"{RESOURCES}/build-platforms.toml": ("Python builds", parse_build_platforms),
        f"{RESOURCES}/pinned_docker_images.cfg": ("Docker images", parse_docker),
        f"{RESOURCES}/virtualenv.toml": ("virtualenv", parse_virtualenv),
        f"{RESOURCES}/nodejs.toml": ("Node.js", parse_nodejs),
        f"{RESOURCES}/python-build-standalone-releases.json": (
            "python-build-standalone",
            parse_standalone,
        ),
    }

    lines = section("Python packages", constraints, parse_pins, ref, fmt_changes)
    others = [f for f in files if f not in constraints and f not in specific]
    for path, (title, parse) in specific.items():
        if path not in files:
            continue
        if found := section(title, [path], parse, ref):
            lines += found
        else:
            # Changed outside the parsed fields
            others.append(path)

    if others:
        lines += ["### Other files", "", *(f"- `{f}`" for f in sorted(others)), ""]

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="HEAD", help="git ref to compare with")
    args = parser.parse_args()
    print(summarize(args.ref))


if __name__ == "__main__":
    main()

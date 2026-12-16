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
from collections import defaultdict
from pathlib import Path

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

RESOURCES = "cibuildwheel/resources"
PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)", re.MULTILINE)

Changes = dict[str, set[tuple[str | None, str | None]]]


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


def compare(changes: Changes, old: dict[str, str], new: dict[str, str]) -> None:
    for key in old.keys() | new.keys():
        if old.get(key) != new.get(key):
            # Keys may carry a "|detail" suffix to keep entries unique while parsing
            changes[key.split("|")[0]].add((old.get(key), new.get(key)))


def fmt_pair(old: str | None, new: str | None) -> str:
    if old is None:
        return f"added `{new}`"
    if new is None:
        return f"removed `{old}`"
    return f"`{old}` → `{new}`"


def fmt_changes(changes: Changes) -> list[str]:
    return [
        f"- {name}: {', '.join(fmt_pair(*p) for p in sorted(pairs, key=str))}"
        for name, pairs in sorted(changes.items())
    ]


def group_by_pair(changes: Changes) -> list[str]:
    """Collapse many keys with the same change into one line."""
    grouped: dict[tuple[str | None, str | None], list[str]] = defaultdict(list)
    for name, pairs in changes.items():
        for pair in pairs:
            grouped[pair].append(name)
    lines = [(", ".join(sorted(names)), fmt_pair(*pair)) for pair, names in grouped.items()]
    return [f"- {names}: {pair}" for names, pair in sorted(lines)]


def parse_pins(text: str) -> dict[str, str]:
    return {name.lower().replace("_", "-"): ver for name, ver in PIN_RE.findall(text)}


def parse_build_platforms(text: str) -> dict[str, str]:
    data = tomllib.loads(text)
    result = {}
    for platform, info in data.items():
        for config in info["python_configurations"]:
            url = config.get("url")
            value = url.rsplit("/", 1)[-1] if url else config["version"]
            result[f"{platform}|{config['identifier']}"] = value
    return result


def parse_docker(text: str) -> dict[str, str]:
    parser = configparser.ConfigParser()
    parser.read_string(text)
    result = {}
    for section in parser.sections():
        for key, value in parser.items(section):
            result[f"{key}|{section}"] = value.partition("#")[2].strip()
    return result


def parse_virtualenv(text: str) -> dict[str, str]:
    return {k: v["version"] for k, v in tomllib.loads(text).items()}


def parse_nodejs(text: str) -> dict[str, str]:
    return {k: v for k, v in tomllib.loads(text).items() if k != "url"}


def parse_standalone(text: str) -> dict[str, str]:
    return {"python-build-standalone": json.loads(text)["releases"][0]["tag"]}


def section(
    title: str,
    paths: Iterable[str],
    parse: Callable[[str], dict[str, str]],
    ref: str,
    fmt: Callable[[Changes], list[str]] = group_by_pair,
) -> list[str]:
    changes: Changes = defaultdict(set)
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

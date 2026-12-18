from __future__ import annotations

import pytest

from cibuildwheel.platforms import android

TYPE_CHECKING = False
if TYPE_CHECKING:
    from pathlib import Path

# The LDFLAGS which android-env.sh exports for Python 3.13 (Android/android-env.sh).
LDFLAGS = (
    "-Wl,--build-id=sha1 -Wl,--no-rosegment -Wl,-z,max-page-size=16384 "
    "-Wl,--no-undefined -lm -L/python/prefix/lib"
)


def setup_rust_env(tmp_path: Path, identifier: str, env: dict[str, str]) -> dict[str, str]:
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    env = {"CC": "/ndk/bin/clang", "LDFLAGS": LDFLAGS, "VIRTUAL_ENV": str(venv), **env}
    config = android.PythonConfiguration(version="3.13", identifier=identifier, url="", sha256="")
    android.setup_rust(config, tmp_path / "python", env)
    return env


@pytest.mark.parametrize(
    ("identifier", "triplet"),
    [
        ("cp313-android_arm64_v8a", "AARCH64_LINUX_ANDROID"),
        ("cp313-android_x86_64", "X86_64_LINUX_ANDROID"),
    ],
)
def test_setup_rust_link_args(tmp_path: Path, identifier: str, triplet: str) -> None:
    env = setup_rust_env(tmp_path, identifier, {})

    assert env[f"CARGO_TARGET_{triplet}_LINKER"] == "/ndk/bin/clang"
    # Without -Wl,-z,max-page-size=16384, NDK r27 links Rust extensions with 4 KB
    # alignment, and they can't be loaded on devices with 16 KB pages.
    assert env[f"CARGO_TARGET_{triplet}_RUSTFLAGS"] == (
        "-C link-arg=-Wl,--build-id=sha1 -C link-arg=-Wl,--no-rosegment "
        "-C link-arg=-Wl,-z,max-page-size=16384 -C link-arg=-Wl,--no-undefined"
    )


def test_setup_rust_user_rustflags(tmp_path: Path) -> None:
    env = setup_rust_env(
        tmp_path,
        "cp313-android_arm64_v8a",
        {"CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS": "-C link-arg=-Wl,-z,max-page-size=65536"},
    )

    # The user's flags come last, so they take priority.
    assert env["CARGO_TARGET_AARCH64_LINUX_ANDROID_RUSTFLAGS"].endswith(
        "-C link-arg=-Wl,-z,max-page-size=16384 -C link-arg=-Wl,--no-undefined "
        "-C link-arg=-Wl,-z,max-page-size=65536"
    )

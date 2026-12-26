from __future__ import annotations

from pathlib import Path

import pytest

from cibuildwheel import errors
from cibuildwheel.platforms.android import PythonConfiguration, create_cmake_toolchain


def _config() -> PythonConfiguration:
    return PythonConfiguration(
        version="3.14",
        identifier="cp314-android_x86_64",
        url="https://example.com/python.tar.gz",
        sha256="0" * 64,
    )


def test_cmake_toolchain_sets_ndk_version(tmp_path: Path) -> None:
    python_dir = tmp_path / "python"
    python_dir.mkdir()
    (python_dir / "android-env.sh").write_text(
        "#!/bin/sh\nndk_version=27.3.13750724\n", encoding="UTF-8"
    )
    build_path = tmp_path / "build"
    build_path.mkdir()
    build_env: dict[str, str] = {}

    create_cmake_toolchain(_config(), build_path, python_dir, build_env)

    toolchain = Path(build_env["CMAKE_TOOLCHAIN_FILE"]).read_text(encoding="UTF-8")
    assert "set(ANDROID_NDK_MAJOR 27)" in toolchain
    assert "set(ANDROID_NDK_MINOR 3)" in toolchain


def test_cmake_toolchain_requires_ndk_version(tmp_path: Path) -> None:
    python_dir = tmp_path / "python"
    python_dir.mkdir()
    (python_dir / "android-env.sh").write_text("#!/bin/sh\n", encoding="UTF-8")
    build_path = tmp_path / "build"
    build_path.mkdir()

    with pytest.raises(errors.FatalError, match="Could not determine NDK version"):
        create_cmake_toolchain(_config(), build_path, python_dir, {})

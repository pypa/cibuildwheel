from __future__ import annotations

import os
import platform as platform_module
import shlex
import textwrap
import unittest.mock
from pathlib import Path
from typing import Literal

import build.__main__ as build_main
import pytest

from cibuildwheel import errors
from cibuildwheel.bashlex_eval import local_environment_executor
from cibuildwheel.frontend import (
    BuildFrontendConfig,
    _get_config_settings_flags,
    get_build_frontend_extra_flags,
    parse_config_settings,
    prepare_config_settings,
)
from cibuildwheel.logger import Logger
from cibuildwheel.options import (
    CONFIG_FILE_NAMES,
    CommandLineArguments,
    Options,
    _get_pinned_container_images,
)
from cibuildwheel.platforms import ALL_PLATFORM_MODULES, get_build_identifiers
from cibuildwheel.platforms.pyodide import (
    PyodideXBuildEnvInfo,
    validate_pyodide_target_python,
)
from cibuildwheel.platforms.pyodide import (
    PythonConfiguration as PyodidePythonConfiguration,
)
from cibuildwheel.util import resources
from cibuildwheel.util.packaging import DependencyConstraints

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from cibuildwheel.frontend import ConfigSettings
    from cibuildwheel.typing import PlatformName

PYPROJECT_1 = """
[tool.cibuildwheel]
build = ["cp38-*", "cp313-*"]
skip = ["*musllinux*"]
archs = ["auto64", "auto32"]
environment = {FOO="BAR"}

test-command = "pyproject"
test-sources = ["test", "other dir"]

manylinux-x86_64-image = "manylinux_2_28"

environment-pass = ["EXAMPLE_ENV"]

pyodide-version = "0.29.4"

[tool.cibuildwheel.macos]
test-requires = "else"

[[tool.cibuildwheel.overrides]]
select = "cp313-*"
test-command = "pyproject-override"
manylinux-x86_64-image = "manylinux_2_34"
"""


@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_options_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config_file_name: str) -> None:
    with tmp_path.joinpath(config_file_name).open("w") as f:
        f.write(PYPROJECT_1)

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    monkeypatch.setattr(platform_module, "machine", lambda: "x86_64")

    options = Options(platform="linux", command_line_arguments=args, env={})

    module = ALL_PLATFORM_MODULES["linux"]
    identifiers = get_build_identifiers(
        platform_module=module,
        build_selector=options.globals.build_selector,
        architectures=options.globals.architectures,
    )

    override_display = """\
  *: pyproject
  cp313-manylinux_x86_64, cp313-manylinux_i686: pyproject-override"""
    print(options.summary(identifiers))

    assert override_display in options.summary(identifiers)

    default_build_options = options.build_options(identifier=None)

    assert default_build_options.environment.as_dictionary(prev_environment={}) == {"FOO": "BAR"}

    all_pinned_container_images = _get_pinned_container_images()
    pinned_x86_64_container_image = all_pinned_container_images["x86_64"]

    local = options.build_options("cp38-manylinux_x86_64")
    assert local.manylinux_images is not None
    assert local.test_command == "pyproject"
    assert local.test_sources == ["test", "other dir"]
    assert local.manylinux_images["x86_64"] == pinned_x86_64_container_image["manylinux_2_28"]

    local = options.build_options("cp313-manylinux_x86_64")
    assert local.manylinux_images is not None
    assert local.test_command == "pyproject-override"
    assert local.test_sources == ["test", "other dir"]
    assert local.manylinux_images["x86_64"] == pinned_x86_64_container_image["manylinux_2_34"]

    local = options.build_options("cp312-pyodide_wasm32")
    assert local.pyodide_version == "0.29.4"


@pytest.fixture
def make_pyodide_xbuildenv_info() -> Callable[[str, str], PyodideXBuildEnvInfo]:
    def _make(version: str, python: str) -> PyodideXBuildEnvInfo:
        return {
            "version": version,
            "python": python,
            "emscripten": "5.0.3",
            "pyodide_build": {"min": None, "max": None},
            "compatible": True,
        }

    return _make


@pytest.fixture
def make_pyodide_python_configuration() -> Callable[[str, str], PyodidePythonConfiguration]:
    def _make(identifier: str, version: str) -> PyodidePythonConfiguration:
        return PyodidePythonConfiguration(
            version=version,
            identifier=identifier,
            default_pyodide_version="0.0.0",
            node_version="v22",
        )

    return _make


def test_validate_pyodide_target_python_matching(
    make_pyodide_xbuildenv_info: Callable[[str, str], PyodideXBuildEnvInfo],
    make_pyodide_python_configuration: Callable[[str, str], PyodidePythonConfiguration],
) -> None:
    xbuildenv_info = make_pyodide_xbuildenv_info("314.0.0", "3.14.2")
    config = make_pyodide_python_configuration("cp314-pyodide_wasm32", "3.14")
    # should not raise
    validate_pyodide_target_python(xbuildenv_info, config)


def test_validate_pyodide_target_python_mismatch(
    make_pyodide_xbuildenv_info: Callable[[str, str], PyodideXBuildEnvInfo],
    make_pyodide_python_configuration: Callable[[str, str], PyodidePythonConfiguration],
) -> None:
    # a Python 3.14 xbuildenv applied to a cp313-pyodide_wasm32 build, when a global
    # pyodide-version is set across mismatched targets
    xbuildenv_info = make_pyodide_xbuildenv_info("314.0.0", "3.14.2")
    config = make_pyodide_python_configuration("cp313-pyodide_wasm32", "3.13")

    with pytest.raises(errors.ConfigurationError) as exc_info:
        validate_pyodide_target_python(xbuildenv_info, config)

    message = str(exc_info.value)
    assert "cp313-pyodide_wasm32" in message
    assert "314.0.0" in message
    assert "3.13" in message
    assert "3.14" in message


def test_test_and_audit_requires_with_dependency_specifiers(tmp_path: Path) -> None:
    """Regression test for https://github.com/pypa/cibuildwheel/issues/2912"""
    pyproject_toml = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        """
[tool.cibuildwheel]
test-requires = [
    "pytest",
    "pyzstd; python_version >= '3.14'",
    "zarr>=3",
]
audit-requires = ["abi3audit; python_version >= '3.9'"]
"""
    )

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="linux", command_line_arguments=args, env={})
    build_options = options.build_options(identifier=None)

    assert build_options.test_requires == [
        "pytest",
        "pyzstd; python_version >= '3.14'",
        "zarr>=3",
    ]
    assert build_options.audit_requires == ["abi3audit; python_version >= '3.9'"]


@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_passthrough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config_file_name: str
) -> None:
    with tmp_path.joinpath(config_file_name).open("w") as f:
        f.write(PYPROJECT_1)

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    monkeypatch.setattr(platform_module, "machine", lambda: "x86_64")

    options = Options(platform="linux", command_line_arguments=args, env={"EXAMPLE_ENV": "ONE"})

    default_build_options = options.build_options(identifier=None)

    assert default_build_options.environment.as_dictionary(prev_environment={}) == {
        "FOO": "BAR",
        "EXAMPLE_ENV": "ONE",
    }


@pytest.mark.parametrize(
    "env_var_value",
    [
        "normal value",
        '"value wrapped in quotes"',
        "an unclosed single-quote: '",
        'an unclosed double-quote: "',
        "string\nwith\ncarriage\nreturns\n",
        "a trailing backslash \\",
    ],
)
def test_passthrough_evil(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_var_value: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    monkeypatch.setattr(platform_module, "machine", lambda: "x86_64")
    options = Options(
        platform="linux",
        command_line_arguments=args,
        env={"CIBW_ENVIRONMENT_PASS_LINUX": "ENV_VAR", "ENV_VAR": env_var_value},
    )

    parsed_environment = options.build_options(identifier=None).environment
    assert parsed_environment.as_dictionary(prev_environment={}) == {"ENV_VAR": env_var_value}


@pytest.mark.parametrize(
    "env_var_value",
    [
        "normal value",
        "string\nwith\ncarriage\nreturns\n",
    ],
)
@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_toml_environment_special_characters(
    tmp_path: Path, env_var_value: str, config_file_name: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath(config_file_name).write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel.environment]
            EXAMPLE='''{env_var_value}'''
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    parsed_environment = options.build_options(identifier=None).environment
    assert parsed_environment.as_dictionary(prev_environment={}) == {"EXAMPLE": env_var_value}


@pytest.mark.parametrize(
    "env_var_value",
    [
        '"value wrapped in quotes"',
        'an unclosed double-quote: "',
        "a trailing backslash \\",
    ],
)
@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_toml_environment_parse_error(
    tmp_path: Path, env_var_value: str, config_file_name: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath(config_file_name).write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel.environment]
            EXAMPLE='''{env_var_value}'''
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    with pytest.raises(errors.ConfigurationError, match="Malformed environment option"):
        options.build_options(identifier=None)


@pytest.mark.parametrize(
    ("toml_assignment", "result_value"),
    [
        ('TEST_VAR="simple_value"', "simple_value"),
        # spaces
        ('TEST_VAR="simple value"', "simple value"),
        # env var
        ('TEST_VAR="$PARAM"', "spam"),
        ('TEST_VAR="$PARAM $PARAM"', "spam spam"),
        # env var extension
        ('TEST_VAR="before:$PARAM:after"', "before:spam:after"),
        # env var extension with spaces
        ('TEST_VAR="before $PARAM after"', "before spam after"),
        # literal $
        (r'TEST_VAR="before\\$after"', "before$after"),
        (r'TEST_VAR="\\$PARAM"', "$PARAM"),
        # literal quotes and backslashes need both TOML and Bash escaping
        (r'TEST_VAR="\\\"value wrapped in quotes\\\""', '"value wrapped in quotes"'),
        (r'TEST_VAR="an unclosed double-quote: \\\""', 'an unclosed double-quote: "'),
        (r'TEST_VAR="a trailing backslash \\\\"', "a trailing backslash \\"),
        # unescaped Bash quotes are interpreted, not preserved
        ("TEST_VAR='a\"b\"c'", "abc"),
    ],
)
@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_toml_environment_quoting(
    tmp_path: Path, toml_assignment: str, result_value: str, config_file_name: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath(config_file_name).write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel.environment]
            {toml_assignment}
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    parsed_environment = options.build_options(identifier=None).environment
    environment_values = parsed_environment.as_dictionary(
        prev_environment={**os.environ, "PARAM": "spam"},
        executor=local_environment_executor,
    )

    assert environment_values["TEST_VAR"] == result_value


@pytest.mark.parametrize(
    ("toml_assignment", "result_name", "result_create_args", "result_disable_host_mount"),
    [
        (
            'container-engine = "podman"',
            "podman",
            (),
            False,
        ),
        (
            'container-engine = {name = "podman"}',
            "podman",
            (),
            False,
        ),
        (
            'container-engine = "docker; create_args: --some-option"',
            "docker",
            ("--some-option",),
            False,
        ),
        (
            'container-engine = {name = "docker", create-args = ["--some-option"]}',
            "docker",
            ("--some-option",),
            False,
        ),
        (
            'container-engine = {name = "docker", create-args = ["--some-option", "value that contains spaces"]}',
            "docker",
            ("--some-option", "value that contains spaces"),
            False,
        ),
        (
            'container-engine = {name = "docker", create-args = ["--some-option", "value;that;contains;semicolons"]}',
            "docker",
            ("--some-option", "value;that;contains;semicolons"),
            False,
        ),
        (
            'container-engine = {name = "docker", disable-host-mount = true}',
            "docker",
            (),
            True,
        ),
        (
            'container-engine = {name = "docker", disable_host_mount = true}',
            "docker",
            (),
            True,
        ),
    ],
)
def test_container_engine_option(
    tmp_path: Path,
    toml_assignment: str,
    result_name: str,
    result_create_args: tuple[str, ...],
    result_disable_host_mount: bool,
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            {toml_assignment}
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    parsed_container_engine = options.build_options(None).container_engine

    assert parsed_container_engine.name == result_name
    assert parsed_container_engine.create_args == result_create_args
    assert parsed_container_engine.disable_host_mount == result_disable_host_mount


def test_environment_pass_references() -> None:
    options = Options(
        platform="linux",
        command_line_arguments=CommandLineArguments.defaults(),
        env={
            "CIBW_ENVIRONMENT_PASS_LINUX": "STARTER MAIN_COURSE",
            "STARTER": "green eggs",
            "MAIN_COURSE": "ham",
            "CIBW_ENVIRONMENT": 'MEAL="$STARTER and $MAIN_COURSE"',
        },
    )
    parsed_environment = options.build_options(identifier=None).environment
    assert parsed_environment.as_dictionary(prev_environment={}) == {
        "MEAL": "green eggs and ham",
        "STARTER": "green eggs",
        "MAIN_COURSE": "ham",
    }


@pytest.mark.parametrize(
    ("toml_assignment", "result_name", "result_args"),
    [
        (
            "",
            None,
            None,
        ),
        (
            'build-frontend = "build"',
            "build",
            [],
        ),
        (
            'build-frontend = "uv"',
            "uv",
            [],
        ),
        (
            'build-frontend = {name = "build"}',
            "build",
            [],
        ),
        (
            'build-frontend = "pip; args: --some-option"',
            "pip",
            ["--some-option"],
        ),
        (
            'build-frontend = {name = "pip", args = ["--some-option"]}',
            "pip",
            ["--some-option"],
        ),
    ],
)
def test_build_frontend_option(
    tmp_path: Path, toml_assignment: str, result_name: str, result_args: list[str]
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            {toml_assignment}
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    parsed_build_frontend = options.build_options(identifier=None).build_frontend

    if toml_assignment:
        assert parsed_build_frontend.name == result_name
        assert parsed_build_frontend.args == result_args
    else:
        assert parsed_build_frontend.name == "build"
        assert parsed_build_frontend.args == ()


def test_build_frontend_whitespace_value_raises(tmp_path: Path) -> None:
    # a whitespace-only build-frontend used to escape as a raw KeyError: 'name'
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(
        platform="linux", command_line_arguments=args, env={"CIBW_BUILD_FRONTEND": " "}
    )
    with pytest.raises(errors.ConfigurationError, match="Missing build frontend name"):
        options.build_options(identifier=None)


def test_pyodide_build_frontend_default(tmp_path: Path) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath("pyproject.toml").write_text("[tool.cibuildwheel]\n")

    options = Options(platform="pyodide", command_line_arguments=args, env={})
    build_frontend = options.build_options(identifier=None).build_frontend

    assert build_frontend.name == "pyodide-build"
    assert build_frontend.args == []


def test_pyodide_build_frontend_args(tmp_path: Path) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            """\
            [tool.cibuildwheel.pyodide]
            build-frontend = {name = "pyodide-build", args = ["--exports=whole_archive"]}
            """
        )
    )

    options = Options(platform="pyodide", command_line_arguments=args, env={})
    build_frontend = options.build_options(identifier=None).build_frontend

    assert build_frontend.name == "pyodide-build"
    assert build_frontend.args == ["--exports=whole_archive"]


@pytest.mark.parametrize(
    "build_frontend_str",
    ["default", "pip", "build", "build[uv]", "uv"],
)
def test_pyodide_global_build_frontend_coerced(tmp_path: Path, build_frontend_str: str) -> None:
    """A global non-pyodide frontend setting is coerced to pyodide-build, not an error."""
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            build-frontend = "{build_frontend_str}"
            """
        )
    )

    options = Options(platform="pyodide", command_line_arguments=args, env={})
    build_frontend = options.build_options(identifier=None).build_frontend

    assert build_frontend.name == "pyodide-build"


@pytest.mark.parametrize(
    ("platform", "build_frontend_str"),
    [
        ("linux", "pyodide-build"),
        ("macos", "pyodide-build"),
        ("windows", "pyodide-build"),
        ("android", "pyodide-build"),
        ("ios", "pyodide-build"),
    ],
)
def test_build_frontend_platform_mismatch(
    tmp_path: Path, platform: PlatformName, build_frontend_str: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            build-frontend = "{build_frontend_str}"
            """
        )
    )

    options = Options(platform=platform, command_line_arguments=args, env={})
    with pytest.raises(errors.ConfigurationError):
        options.build_options(identifier=None)


def test_override_unknown_option_raises(tmp_path: Path) -> None:
    # an unknown option name inside an override used to be silently ignored by
    # the cascade; it must error like an unknown top-level key does
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    pyproject_toml: Path = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent(
            """
            [[tool.cibuildwheel.overrides]]
            select = "cp37*"
            # "test-requirments" is a deliberate typo - an unknown option name
            # that the validation must reject with a did-you-mean hint
            test-requirments = "pytest"
            """
        ),
        encoding="utf-8",
    )

    with pytest.raises(errors.ConfigurationError, match="Perhaps you meant 'test-requires'"):
        Options(platform="linux", command_line_arguments=args, env={})


@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_override_inherit_environment(tmp_path: Path, config_file_name: str) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath(config_file_name).write_text(
        textwrap.dedent(
            """\
            [tool.cibuildwheel]
            environment = {FOO="BAR", "HAM"="EGGS"}

            [[tool.cibuildwheel.overrides]]
            select = "cp37*"
            inherit.environment = "append"
            environment = {FOO="BAZ", "PYTHON"="MONTY"}
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    parsed_environment = options.build_options(identifier=None).environment
    assert parsed_environment.as_dictionary(prev_environment={}) == {
        "FOO": "BAR",
        "HAM": "EGGS",
    }

    assert options.build_options("cp37-manylinux_x86_64").environment.as_dictionary(
        prev_environment={}
    ) == {
        "FOO": "BAZ",
        "HAM": "EGGS",
        "PYTHON": "MONTY",
    }


@pytest.mark.parametrize("config_file_name", CONFIG_FILE_NAMES)
def test_override_inherit_environment_with_references(
    tmp_path: Path, config_file_name: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    tmp_path.joinpath(config_file_name).write_text(
        textwrap.dedent(
            """\
            [tool.cibuildwheel]
            environment = {PATH="/opt/bin:$PATH"}

            [[tool.cibuildwheel.overrides]]
            select = "cp37*"
            inherit.environment = "append"
            environment = {PATH="/opt/local/bin:$PATH"}
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={"MONTY": "PYTHON"})
    parsed_environment = options.build_options(identifier=None).environment
    prev_environment = {"PATH": "/usr/bin:/bin"}
    assert parsed_environment.as_dictionary(prev_environment=prev_environment) == {
        "PATH": "/opt/bin:/usr/bin:/bin",
    }

    assert options.build_options("cp37-manylinux_x86_64").environment.as_dictionary(
        prev_environment=prev_environment
    ) == {
        "PATH": "/opt/local/bin:/opt/bin:/usr/bin:/bin",
    }


@pytest.mark.parametrize(
    ("toml_assignment", "base_file_path", "packages"),
    [
        ("", resources.CONSTRAINTS, []),
        ("dependency-versions = 'pinned'", resources.CONSTRAINTS, []),
        ("dependency-versions = 'latest'", None, []),
        ("dependency-versions = 'constraints file.txt'", Path("constraints file.txt"), []),
        (
            "dependency-versions = \"file:'constraints file.txt'\"",
            Path("constraints file.txt"),
            [],
        ),
        (
            "dependency-versions = {file = 'constraints file.txt'}",
            Path("constraints file.txt"),
            [],
        ),
        (
            "dependency-versions = 'packages: foo==1.2.3 bar==4.5.6'",
            None,
            ["foo==1.2.3", "bar==4.5.6"],
        ),
    ],
)
def test_dependency_versions_toml(
    tmp_path: Path,
    toml_assignment: str,
    base_file_path: Path | None,
    packages: list[str] | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    (tmp_path / "constraints file.txt").write_text("")
    monkeypatch.chdir(tmp_path)

    pyproject_toml: Path = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            {toml_assignment}
            """
        )
    )

    options = Options(platform="linux", command_line_arguments=args, env={})
    parsed_dependency_constraints = options.build_options(None).dependency_constraints
    if base_file_path is None and packages is None:
        assert parsed_dependency_constraints == DependencyConstraints.latest()
    else:
        if parsed_dependency_constraints.base_file_path and base_file_path:
            assert parsed_dependency_constraints.base_file_path.samefile(base_file_path)
        else:
            assert parsed_dependency_constraints.base_file_path == base_file_path
        assert parsed_dependency_constraints.packages == packages


@pytest.mark.parametrize(
    ("image", "deprecated", "raises"),
    [
        ("manylinux1", True, True),
        ("manylinux2010", True, True),
        ("manylinux2014", False, False),
        ("manylinux_2_24", True, True),
        ("manylinux_2_28", False, False),
        ("manylinux_2_34", False, False),
        ("musllinux_1_1", True, True),
        ("musllinux_1_2", False, False),
    ],
)
def test_deprecated_image(
    image: str, deprecated: bool, raises: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    assert not raises or deprecated
    args = CommandLineArguments.defaults()
    env = {
        "CIBW_ARCHS": "x86_64",
        "CIBW_MANYLINUX_X86_64_IMAGE": image if image.startswith("manylinux") else "",
        "CIBW_MUSLLINUX_X86_64_IMAGE": image if image.startswith("musllinux") else "",
    }
    options = Options(platform="linux", command_line_arguments=args, env=env)
    try:
        bo = options.build_options(None)
        assert not raises
    except errors.DeprecationError:
        assert raises
        return
    images = bo.manylinux_images if image.startswith("manylinux") else bo.musllinux_images
    assert images is not None
    resolved_image = images["x86_64"]
    captured = capsys.readouterr()
    if deprecated:
        assert f"Deprecated image {image!r}" in captured.err
        assert f"{resolved_image!r}" in captured.err
    else:
        assert "Deprecated image" not in captured.err


@pytest.mark.parametrize(
    ("frontend", "verbosity", "result"),
    [
        ("pip", 3, ["-Ca=", "-Cb=", "-1", "-vvv"]),
        ("pip", 2, ["-Ca=", "-Cb=", "-1", "-vv"]),
        ("pip", -1, ["-Ca=", "-Cb=", "-1", "-q"]),
        ("uv", -1, ["-Ca=", "-Cb=", "-1", "-q"]),
        ("build", -1, ["-Ca=", "-Cb=", "-1", "-q"]),
        ("build[uv]", -1, ["-Ca=", "-Cb=", "-1", "-q"]),
        ("build", 0, ["-Ca=", "-Cb=", "-1"]),
        ("build", 1, ["-Ca=", "-Cb=", "-1"]),
        ("build", 2, ["-Ca=", "-Cb=", "-1", "-v"]),
        ("build", 3, ["-Ca=", "-Cb=", "-1", "-vv"]),
        ("build[uv]", 3, ["-Ca=", "-Cb=", "-1", "-vv"]),
        ("uv", 3, ["-Ca=", "-Cb=", "-1", "-vv"]),
        ("pyodide-build", -1, ["-Ca=", "-Cb=", "-1"]),
        ("pyodide-build", 0, ["-Ca=", "-Cb=", "-1"]),
        ("pyodide-build", 1, ["-Ca=", "-Cb=", "-1", "-v"]),
        ("pyodide-build", 2, ["-Ca=", "-Cb=", "-1", "-vv"]),
        ("pyodide-build", 3, ["-Ca=", "-Cb=", "-1", "-vv"]),
    ],
)
def test_get_build_frontend_extra_flags(
    frontend: Literal["pip", "build", "build[uv]", "uv", "pyodide-build"],
    verbosity: int,
    result: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_warning = unittest.mock.MagicMock()
    monkeypatch.setattr(Logger, "warning", mock_warning)
    build_frontend = BuildFrontendConfig(frontend, ["-1"])
    args = get_build_frontend_extra_flags(
        build_frontend=build_frontend, verbosity_level=verbosity, config_settings={"a": "", "b": ""}
    )

    assert args == result
    mock_warning.assert_not_called()


@pytest.mark.parametrize(
    ("config_settings", "expected"),
    [
        (
            {"setup-args": "--cross-file={project}/meson_cross_files/windows-386.ini"},
            {"setup-args": "--cross-file=C:/project/meson_cross_files/windows-386.ini"},
        ),
        (
            {"setup-args": "--cross-file={package}/meson_cross_files/windows-386.ini"},
            {"setup-args": "--cross-file=C:/project/pkg/meson_cross_files/windows-386.ini"},
        ),
        (
            {"setup-args": ["--cross-file={package}/a.ini", "--libdir={project}/lib"]},
            {"setup-args": ["--cross-file=C:/project/pkg/a.ini", "--libdir=C:/project/lib"]},
        ),
    ],
)
def test_prepare_config_settings(config_settings: ConfigSettings, expected: ConfigSettings) -> None:
    assert (
        prepare_config_settings(config_settings, project="C:/project", package="C:/project/pkg")
        == expected
    )


@pytest.mark.parametrize(
    ("project", "package"),
    [
        (R"C:\Users\John Doe\project", R"C:\Users\John Doe\project\pkg"),
        ("/home/me/my project", "/home/me/my project/pkg"),
    ],
)
def test_prepare_config_settings_special_chars(project: str, package: str) -> None:
    config_settings = parse_config_settings(
        "setup-args=--cross-file={package}/cross.ini other-setting={project}"
    )
    prepared = prepare_config_settings(config_settings, project=project, package=package)
    assert prepared == {
        "setup-args": f"--cross-file={package}/cross.ini",
        "other-setting": project,
    }
    assert _get_config_settings_flags(prepared) == [
        f"-Csetup-args=--cross-file={package}/cross.ini",
        f"-Cother-setting={project}",
    ]


@pytest.mark.parametrize(
    ("config_settings_str", "expected_parsed", "expected_flags"),
    [
        ("", {}, []),
        (
            "--with-c-extensions",
            {"--with-c-extensions": ""},
            ["-C--with-c-extensions="],
        ),
        (
            "--with-c-extensions --with-c-extensions",
            {"--with-c-extensions": ["", ""]},
            ["-C--with-c-extensions=", "-C--with-c-extensions="],
        ),
        (
            "--with-c-extensions tag=one tag=two",
            {"--with-c-extensions": "", "tag": ["one", "two"]},
            ["-C--with-c-extensions=", "-Ctag=one", "-Ctag=two"],
        ),
        (
            "flag= bare-key= another-flag",
            {"flag": "", "bare-key": "", "another-flag": ""},
            ["-Cflag=", "-Cbare-key=", "-Canother-flag="],
        ),
        (
            'setup-args=-Dfoo=bar setup-args="--vsenv" --pure',
            {"setup-args": ["-Dfoo=bar", "--vsenv"], "--pure": ""},
            ["-Csetup-args=-Dfoo=bar", "-Csetup-args=--vsenv", "-C--pure="],
        ),
        (
            'spaced="hello world" dquote=\'say "hi"\' squote="it\'s ok" eq=x=y=z key==val',
            {
                "spaced": "hello world",
                "dquote": 'say "hi"',
                "squote": "it's ok",
                "eq": "x=y=z",
                "key": "=val",
            },
            [
                "-Cspaced=hello world",
                '-Cdquote=say "hi"',
                "-Csquote=it's ok",
                "-Ceq=x=y=z",
                "-Ckey==val",
            ],
        ),
        (
            '"my key"="my val" -=val --=val -a=1 --opt=-val',
            {"my key": "my val", "-": "val", "--": "val", "-a": "1", "--opt": "-val"},
            ["-Cmy key=my val", "-C-=val", "-C--=val", "-C-a=1", "-C--opt=-val"],
        ),
        (
            r"""tag=one other=val tag=two winpath='C:\Users\John Doe\cross.ini' json='{"k": "a=b"}'""",
            {
                "tag": ["one", "two"],
                "other": "val",
                "winpath": R"C:\Users\John Doe\cross.ini",
                "json": '{"k": "a=b"}',
            },
            [
                "-Ctag=one",
                "-Ctag=two",
                "-Cother=val",
                R"-Cwinpath=C:\Users\John Doe\cross.ini",
                '-Cjson={"k": "a=b"}',
            ],
        ),
        (
            "=onlyval",
            {"": "onlyval"},
            ["-C", "=onlyval"],
        ),
        (
            '""',
            {"": ""},
            ["-C", "="],
        ),
    ],
)
def test_parse_and_format_config_settings(
    config_settings_str: str,
    expected_parsed: ConfigSettings,
    expected_flags: list[str],
) -> None:
    parsed = parse_config_settings(config_settings_str)
    assert parsed == expected_parsed
    assert _get_config_settings_flags(parsed) == expected_flags


def _parse_via_build_cli(flags: list[str]) -> ConfigSettings:
    parser = build_main.main_parser()
    args = parser.parse_args(flags)
    result: ConfigSettings = {}
    for arg in args.config_settings or []:
        setting, _, value = arg.partition("=")
        existing = result.get(setting)
        if existing is None:
            result[setting] = value
        elif isinstance(existing, str):
            result[setting] = [existing, value]
        else:
            existing.append(value)
    return result


@pytest.mark.parametrize(
    "config_settings_str",
    [
        "",
        "--with-c-extensions",
        "--with-c-extensions --with-c-extensions",
        "--with-c-extensions tag=one tag=two empty= eq=a=b",
        'a=1 tag=one tag=two spaced="hello world" dquote=\'say "hi"\' squote="it\'s ok" eq=x=y=z empty= leading=-dash --opt=-val',
        '"my key"="my val" \'k "q"\'=\'v "q"\' "k\'s"="v\'s"',
        r"""tag=one other=val tag=two winpath='C:\Users\John Doe\cross.ini' json='{"k": "a=b"}'""",
        "key==val -=val --=val -a=1",
    ],
)
def test_config_settings_build_cli_equivalence(config_settings_str: str) -> None:
    legacy_flags = [f"-C{token}" for token in shlex.split(config_settings_str)]
    parsed = parse_config_settings(config_settings_str)
    new_flags = _get_config_settings_flags(parsed)
    assert _parse_via_build_cli(new_flags) == _parse_via_build_cli(legacy_flags) == parsed


@pytest.mark.parametrize("frontend", ["pip", "build", "build[uv]", "uv", "pyodide-build"])
def test_config_settings_frontend_roundtrip(
    frontend: Literal["pip", "build", "build[uv]", "uv", "pyodide-build"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_warning = unittest.mock.MagicMock()
    monkeypatch.setattr(Logger, "warning", mock_warning)
    parsed = parse_config_settings(
        '--with-c-extensions tag=one tag=two spaced="hello world" eq=a=b path={package}'
    )
    prepared = prepare_config_settings(parsed, project="/proj", package="/pkg")
    flags = get_build_frontend_extra_flags(
        build_frontend=BuildFrontendConfig(frontend),
        verbosity_level=0,
        config_settings=prepared,
    )
    assert flags == [
        "-C--with-c-extensions=",
        "-Ctag=one",
        "-Ctag=two",
        "-Cspaced=hello world",
        "-Ceq=a=b",
        "-Cpath=/pkg",
    ]
    assert _parse_via_build_cli(flags) == {
        "--with-c-extensions": "",
        "tag": ["one", "two"],
        "spaced": "hello world",
        "eq": "a=b",
        "path": "/pkg",
    }
    mock_warning.assert_not_called()


def test_config_settings_options_parsing_and_inherit(tmp_path: Path) -> None:
    pyproject_toml = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent("""\
            [tool.cibuildwheel]
            config-settings = '--with-c-extensions tag=one spaced="hello world"'

            [[tool.cibuildwheel.overrides]]
            select = "cp312-*"
            inherit.config-settings = "append"
            config-settings = { extra = ["a", "b"] }
        """)
    )
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="linux", command_line_arguments=args, env={})
    assert options.build_options("cp313-manylinux_x86_64").config_settings == {
        "--with-c-extensions": "",
        "tag": "one",
        "spaced": "hello world",
    }
    assert options.build_options("cp312-manylinux_x86_64").config_settings == {
        "--with-c-extensions": "",
        "tag": "one",
        "spaced": "hello world",
        "extra": ["a", "b"],
    }


def test_config_settings_malformed_raises_configuration_error(tmp_path: Path) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path
    options = Options(
        platform="linux",
        command_line_arguments=args,
        env={"CIBW_CONFIG_SETTINGS": 'key="unterminated'},
    )
    with pytest.raises(errors.ConfigurationError, match="Malformed config-settings option"):
        options.build_options("cp312-manylinux_x86_64")


@pytest.mark.parametrize(
    ("definition", "expected_args"),
    [
        ("", ()),
        ('test-runtime = ""', ()),
        ("test-runtime = {}", ()),
        ('test-runtime = {args = ""}', []),
        ('test-runtime = "args: --simulator foo"', ["--simulator", "foo"]),
        ('test-runtime = {args = ["--simulator", "foo"]}', ["--simulator", "foo"]),
    ],
)
def test_test_runtime_handling(
    tmp_path: Path, definition: str, expected_args: Sequence[str] | None
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    pyproject_toml: Path = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            {definition}
            """
        )
    )

    options = Options(platform="ios", command_line_arguments=args, env={})

    local = options.build_options("cp313-ios_13_0_arm64_iphoneos")
    assert local.test_runtime.args == expected_args


@pytest.mark.parametrize(
    ("platform", "platform_envvar"),
    [
        ("android", "CIBW_TEST_RUNTIME_ANDROID"),
        ("ios", "CIBW_TEST_RUNTIME_IOS"),
    ],
)
def test_test_runtime_platform_environment(
    tmp_path: Path, platform: PlatformName, platform_envvar: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(
        platform=platform,
        command_line_arguments=args,
        env={
            "CIBW_TEST_RUNTIME": "args: --global",
            platform_envvar: "args: --platform-specific",
        },
    )

    assert options.build_options(None).test_runtime.args == ["--platform-specific"]


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        ("", None),
        ("xbuild-tools = []", []),
        ('xbuild-tools = ["cmake", "rustc"]', ["cmake", "rustc"]),
        ('inherit.xbuild-tools = "append"\nxbuild-tools = ["cmake"]', ["cmake"]),
    ],
)
def test_xbuild_tools_handling(tmp_path: Path, definition: str, expected: list[str] | None) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    pyproject_toml: Path = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            {definition}
            """
        )
    )

    options = Options(platform="ios", command_line_arguments=args, env={})

    local = options.build_options("cp313-ios_13_0_arm64_iphoneos")
    assert local.xbuild_tools == expected

    summary = options.summary(["cp313-ios_13_0_arm64_iphoneos"], skip_unset=True)
    # The summary should distinguish explicit values, including [], from the unset default.
    assert ("xbuild_tools:" in summary) is (expected is not None)


DEFAULT_XBUILD_FILES = {
    "numpy": [
        "numpy/_core/include/numpy/_numpyconfig.h",
        "numpy/_core/include/numpy/numpyconfig.h",
        "numpy/_core/lib/libnpymath.a",
        "numpy/random/lib/libnpyrandom.a",
    ]
}


@pytest.mark.parametrize(
    ("definition", "expected"),
    [
        ("", DEFAULT_XBUILD_FILES),
        ('xbuild-files = ""', {}),
        ('xbuild-files = "package1: file1"', {"package1": ["file1"]}),
        (
            "xbuild-files = \"package1: 'file1 with space'; package2: file2a file2b\"",
            {"package1": ["file1 with space"], "package2": ["file2a", "file2b"]},
        ),
    ],
)
def test_xbuild_files(tmp_path: Path, definition: str, expected: dict[str, list[str]]) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    pyproject_toml: Path = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent(
            f"""\
            [tool.cibuildwheel]
            {definition}
            """
        )
    )

    options = Options(platform="ios", command_line_arguments=args, env={})
    assert options.build_options(None).xbuild_files == expected

    pyproject_toml.write_text(
        "[tool.cibuildwheel.xbuild-files]\n"
        + "\n".join(f"{package} = {files}" for package, files in expected.items())
    )

    options = Options(platform="ios", command_line_arguments=args, env={})
    assert options.build_options(None).xbuild_files == expected


@pytest.mark.parametrize(
    ("present", "expected"),
    [
        (["cibuildwheel.toml", "pyproject.toml"], "cibuildwheel.toml"),
        ([".cibuildwheel.toml", "pyproject.toml"], ".cibuildwheel.toml"),
        (["cibuildwheel.toml", ".cibuildwheel.toml"], "cibuildwheel.toml"),
        (["cibuildwheel.toml", ".cibuildwheel.toml", "pyproject.toml"], "cibuildwheel.toml"),
    ],
)
def test_config_file_priority(tmp_path: Path, present: list[str], expected: str) -> None:
    for name in present:
        tmp_path.joinpath(name).write_text(f'[tool.cibuildwheel]\ntest-command = "{name}"\n')

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="linux", command_line_arguments=args, env={})

    assert options.config_file_path == tmp_path / expected
    assert options.build_options(identifier=None).test_command == expected


def test_config_file_option_overrides_discovery(tmp_path: Path) -> None:
    tmp_path.joinpath("cibuildwheel.toml").write_text(
        '[tool.cibuildwheel]\ntest-command = "discovered"\n'
    )
    tmp_path.joinpath("custom.toml").write_text('[tool.cibuildwheel]\ntest-command = "explicit"\n')

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path
    args.config_file = "{package}/custom.toml"

    options = Options(platform="linux", command_line_arguments=args, env={})

    assert options.build_options(identifier=None).test_command == "explicit"


@pytest.mark.parametrize("config_file_name", ["cibuildwheel.toml", ".cibuildwheel.toml"])
def test_requires_python_with_dedicated_config_file(tmp_path: Path, config_file_name: str) -> None:
    tmp_path.joinpath(config_file_name).write_text("[tool.cibuildwheel]\n")
    tmp_path.joinpath("pyproject.toml").write_text('[project]\nrequires-python = ">=3.12"\n')

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="linux", command_line_arguments=args, env={})

    assert options.package_requires_python_str == ">=3.12"


@pytest.mark.parametrize("config_file_name", ["cibuildwheel.toml", ".cibuildwheel.toml"])
def test_dedicated_config_file_without_pyproject(tmp_path: Path, config_file_name: str) -> None:
    tmp_path.joinpath(config_file_name).write_text(
        '[tool.cibuildwheel]\ntest-command = "dedicated"\n'
    )

    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="linux", command_line_arguments=args, env={})

    assert options.build_options(identifier=None).test_command == "dedicated"
    assert options.package_requires_python_str is None


def test_override_platform_suffixed_key_raises(tmp_path: Path) -> None:
    # the cascade reads override options by their base name only, so
    # platform-suffixed keys can never take effect there; pin the rejection
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    pyproject_toml: Path = tmp_path / "pyproject.toml"
    pyproject_toml.write_text(
        textwrap.dedent(
            """\
            [[tool.cibuildwheel.overrides]]
            select = "cp37*"
            test-command-linux = "echo hi"
            """
        ),
        encoding="utf-8",
    )

    with pytest.raises(errors.ConfigurationError, match="Perhaps you meant 'test-command'"):
        Options(platform="linux", command_line_arguments=args, env={})


@pytest.mark.parametrize(
    "config_file_name", ["cibuildwheel.toml", ".cibuildwheel.toml", "custom.toml"]
)
@pytest.mark.parametrize(
    "contents",
    ['build = ["cp39-*"]\n', "", 'tool = "invalid"\n', '[tool]\ncibuildwheel = "invalid"\n'],
)
def test_dedicated_config_requires_table(
    tmp_path: Path, config_file_name: str, contents: str
) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path
    if config_file_name == "custom.toml":
        args.config_file = "{package}/custom.toml"

    tmp_path.joinpath(config_file_name).write_text(contents, encoding="utf-8")

    with pytest.raises(errors.ConfigurationError, match=r"no \[tool\.cibuildwheel\] table"):
        Options(platform="linux", command_line_arguments=args, env={})


def test_pyproject_config_without_table(tmp_path: Path) -> None:
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path
    args.config_file = "{package}/pyproject.toml"

    tmp_path.joinpath("pyproject.toml").write_text('[project]\nrequires-python = ">=3.12"\n')

    options = Options(platform="linux", command_line_arguments=args, env={})
    assert options.package_requires_python_str == ">=3.12"


@pytest.mark.parametrize(
    ("platform", "select_toml", "identifiers"),
    [
        ("windows", 'select = ["*-win*"]', ["cp314-win32", "cp314-win_amd64"]),
        ("windows", 'select = ["*-win_*"]', ["cp314-win_amd64", "cp314-win_arm64"]),
        ("windows", 'select = ["*-win_*"]', ["cp314-win_amd64"]),
        ("macos", 'select = ["*-macosx_*"]', ["cp314-macosx_x86_64", "cp314-macosx_arm64"]),
        (
            "ios",
            'select = ["*-ios_*"]',
            ["cp314-ios_arm64_iphoneos", "cp314-ios_arm64_iphonesimulator"],
        ),
        (
            "android",
            'select = ["*-android_*"]',
            ["cp314-android_arm64_v8a", "cp314-android_x86_64"],
        ),
        (
            "pyodide",
            'select = ["*-pyodide_*"]',
            ["cp313-pyodide_wasm32", "cp314-pyodide_wasm32"],
        ),
    ],
)
def test_check_before_all_uniform_override_allowed(
    tmp_path: Path,
    platform: PlatformName,
    select_toml: str,
    identifiers: list[str],
) -> None:
    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            f"""\
            [[tool.cibuildwheel.overrides]]
            {select_toml}
            before-all = "echo setup"
            """
        ),
        encoding="utf-8",
    )
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform=platform, command_line_arguments=args, env={})
    options.check_for_invalid_configuration(identifiers)
    assert [options.build_options(i).before_all for i in identifiers] == ["echo setup"] * len(
        identifiers
    )


@pytest.mark.parametrize(
    ("platform", "pretty_name", "select", "identifiers", "expected_summary"),
    [
        (
            "macos",
            "macOS",
            "*-macosx_arm64",
            ["cp314-macosx_x86_64", "cp314-macosx_arm64"],
            "'' (cp314-macosx_x86_64); 'echo custom' (cp314-macosx_arm64)",
        ),
        (
            "windows",
            "Windows",
            "*-win_*",
            ["cp313-win32", "cp313-win_amd64", "cp314-win32", "cp314-win_amd64"],
            "'' (cp313-win32, cp314-win32); 'echo custom' (cp313-win_amd64, cp314-win_amd64)",
        ),
        (
            "ios",
            "iOS",
            "*-ios_arm64_iphoneos",
            ["cp314-ios_arm64_iphoneos", "cp314-ios_arm64_iphonesimulator"],
            "'echo custom' (cp314-ios_arm64_iphoneos); '' (cp314-ios_arm64_iphonesimulator)",
        ),
        (
            "android",
            "Android",
            "*-android_arm64_v8a",
            ["cp314-android_arm64_v8a", "cp314-android_x86_64"],
            "'echo custom' (cp314-android_arm64_v8a); '' (cp314-android_x86_64)",
        ),
        (
            "pyodide",
            "Pyodide",
            "cp314-*",
            ["cp313-pyodide_wasm32", "cp314-pyodide_wasm32"],
            "'' (cp313-pyodide_wasm32); 'echo custom' (cp314-pyodide_wasm32)",
        ),
    ],
)
def test_check_before_all_conflicting_override_all_non_linux_platforms(
    tmp_path: Path,
    platform: PlatformName,
    pretty_name: str,
    select: str,
    identifiers: list[str],
    expected_summary: str,
) -> None:
    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            f"""\
            [[tool.cibuildwheel.overrides]]
            select = "{select}"
            before-all = "echo custom"
            """
        ),
        encoding="utf-8",
    )
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform=platform, command_line_arguments=args, env={})
    with pytest.raises(
        ValueError,
        match=(
            rf"before_all cannot be set to multiple values\. "
            rf"On {pretty_name}, before_all is only run once, at the start of the build\."
        ),
    ) as exc_info:
        options.check_for_invalid_configuration(identifiers)

    message = str(exc_info.value)
    assert "\n" not in message
    assert f"Conflicting values: {expected_summary}." in message
    assert f"[tool.cibuildwheel.{platform}]" in message


def test_check_before_all_conflicting_multiline_and_non_empty_base(tmp_path: Path) -> None:
    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            '''\
            [tool.cibuildwheel.windows]
            before-all = """
            echo base1
            echo base2"""

            [[tool.cibuildwheel.overrides]]
            select = "*-win_amd64"
            before-all = """
            echo amd64_1
            echo amd64_2"""
            '''
        ),
        encoding="utf-8",
    )
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="windows", command_line_arguments=args, env={})
    with pytest.raises(ValueError, match=r"before_all cannot be set to multiple values\.") as exc:
        options.check_for_invalid_configuration(["cp314-win32", "cp314-win_amd64"])

    message = str(exc.value)
    assert "\n" not in message
    assert (
        "Conflicting values: 'echo base1\\necho base2' (cp314-win32); "
        "'echo amd64_1\\necho amd64_2' (cp314-win_amd64)."
    ) in message


def test_check_before_all_conflicting_override_allowed_on_linux(tmp_path: Path) -> None:
    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            """\
            [[tool.cibuildwheel.overrides]]
            select = "*-musllinux_*"
            before-all = "apk add clang-dev"
            """
        ),
        encoding="utf-8",
    )
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path

    options = Options(platform="linux", command_line_arguments=args, env={})
    identifiers = ["cp314-manylinux_x86_64", "cp314-musllinux_x86_64"]
    options.check_for_invalid_configuration(identifiers)
    assert options.build_options("cp314-manylinux_x86_64").before_all == ""
    assert options.build_options("cp314-musllinux_x86_64").before_all == "apk add clang-dev"


def test_check_before_all_empty_identifiers(tmp_path: Path) -> None:
    tmp_path.joinpath("pyproject.toml").write_text(
        textwrap.dedent(
            """\
            [[tool.cibuildwheel.overrides]]
            select = "*-win_*"
            before-all = "echo custom"
            """
        ),
        encoding="utf-8",
    )
    args = CommandLineArguments.defaults()
    args.package_dir = tmp_path
    options = Options(platform="windows", command_line_arguments=args, env={})
    options.check_for_invalid_configuration([])
    with pytest.raises(ValueError, match=r"before_all cannot be set to multiple values\."):
        options.check_for_invalid_configuration(["cp314-win32", "cp314-win_amd64"])

import os
import sys

import pytest

from cibuildwheel.environment import parse_environment

# this command is equivalent to Unix 'echo', but works on Windows too
PYTHON_ECHO = f"'{sys.executable}' -c \"import sys; print(*sys.argv[1:])\""


def test_basic_parsing() -> None:
    environment_recipe = parse_environment("VAR=1 VBR=2")

    environment_dict = environment_recipe.as_dictionary(prev_environment={})

    assert environment_dict == {"VAR": "1", "VBR": "2"}


@pytest.mark.parametrize("ending", ["", "\n"], ids=["no-trailing-newline", "trailing-newline"])
def test_newline_separated(ending: str) -> None:
    environment_recipe = parse_environment(f"VAR=1\nVBR=2\n\nVCR='a b'{ending}")

    environment_dict = environment_recipe.as_dictionary(prev_environment={})

    assert environment_dict == {"VAR": "1", "VBR": "2", "VCR": "a b"}


def test_quotes() -> None:
    environment_recipe = parse_environment("A=1 VAR=\"1 NOT_A_VAR=2\" VBR='vbr'")

    environment_dict = environment_recipe.as_dictionary(prev_environment={})

    assert environment_dict == {"A": "1", "VAR": "1 NOT_A_VAR=2", "VBR": "vbr"}


def test_inheritance() -> None:
    environment_recipe = parse_environment("PATH=$PATH:/usr/local/bin")

    environment_dict = environment_recipe.as_dictionary(prev_environment={"PATH": "/usr/bin"})

    assert environment_dict == {"PATH": "/usr/bin:/usr/local/bin"}


def test_shell_eval() -> None:
    environment_recipe = parse_environment(f'VAR="$({PYTHON_ECHO} "a   test" string)"')

    env_copy = os.environ.copy()
    env_copy.pop("VAR", None)

    environment_dict = environment_recipe.as_dictionary(prev_environment=env_copy)

    assert environment_dict["VAR"] == "a   test string"


def test_shell_eval_and_env() -> None:
    environment_recipe = parse_environment(f'VAR="$({PYTHON_ECHO} "$PREV_VAR" string)"')

    prev_environment = {**os.environ, "PREV_VAR": "1 2 3"}
    environment_dict = environment_recipe.as_dictionary(prev_environment=prev_environment)

    assert environment_dict == {**prev_environment, "VAR": "1 2 3 string"}


def test_empty_var() -> None:
    environment_recipe = parse_environment("CFLAGS=")

    environment_dict = environment_recipe.as_dictionary(prev_environment={"CFLAGS": "-Wall"})

    assert environment_dict == {"CFLAGS": ""}


def test_no_vars() -> None:
    environment_recipe = parse_environment("")

    environment_dict = environment_recipe.as_dictionary(prev_environment={})

    assert environment_dict == {}


def test_no_vars_pass_through() -> None:
    environment_recipe = parse_environment("")

    environment_dict = environment_recipe.as_dictionary(
        prev_environment={"CIBUILDWHEEL": "awesome"}
    )

    assert environment_dict == {"CIBUILDWHEEL": "awesome"}


def test_operators_inside_eval() -> None:
    environment_recipe = parse_environment(
        f'SOMETHING="$({PYTHON_ECHO} a; {PYTHON_ECHO} b; {PYTHON_ECHO} c)"'
    )

    # pass the existing process env so subcommands can be run in the evaluation
    environment_dict = environment_recipe.as_dictionary(prev_environment=os.environ.copy())

    assert environment_dict.get("SOMETHING") == "a\nb\nc"


def test_substitution_with_backslash() -> None:
    environment_recipe = parse_environment('PATH2="somewhere_else;$PATH1"')

    environment_dict = environment_recipe.as_dictionary(prev_environment={"PATH1": "c:\\folder\\"})

    assert environment_dict.get("PATH2") == "somewhere_else;c:\\folder\\"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("\\$X$X", "$Xy", id="escaped-first"),
        pytest.param("\\$X:$X", "$X:y", id="escaped-first-colon"),
        pytest.param("$X\\$X", "y$X", id="expansion-first"),
        pytest.param("$X:$X", "y:y", id="repeated"),
        pytest.param("-Wl,-rpath,\\$ORIGIN:$X", "-Wl,-rpath,$ORIGIN:y", id="origin-rpath"),
        pytest.param('"\\$X$X"', "$Xy", id="double-quoted"),
    ],
)
def test_escaped_dollar_and_expansion(value: str, expected: str) -> None:
    environment_recipe = parse_environment(f"V1={value}")

    environment_dict = environment_recipe.as_dictionary(prev_environment={"X": "y"})

    assert environment_dict == {"X": "y", "V1": expected}


@pytest.mark.xfail(reason="bashlex drops the continuation before recording positions", strict=True)
def test_backslash_newline_keeps_leftmost_replace() -> None:
    environment_recipe = parse_environment("V1=pre\\\n\\$X$X")

    environment_dict = environment_recipe.as_dictionary(prev_environment={"X": "y"})

    assert environment_dict == {"X": "y", "V1": "pre$Xy"}


def test_command_substitutions_run_in_order() -> None:
    calls: list[str] = []

    def executor(command: list[str], env: dict[str, str]) -> str:  # noqa: ARG001
        calls.append(command[-1])
        return command[-1]

    environment_recipe = parse_environment("V1=$(echo a)\\$X$(echo b)")

    environment_dict = environment_recipe.as_dictionary(
        prev_environment={"X": "y"}, executor=executor
    )

    assert environment_dict == {"X": "y", "V1": "a$Xb"}
    assert calls == ["a", "b"]


def test_awkwardly_quoted_variable() -> None:
    environment_recipe = parse_environment(
        f'VAR2=something"like this""$VAR1"$VAR1$({PYTHON_ECHO} "there is more")"$({PYTHON_ECHO} "and more!")"'
    )

    prev_environment = {**os.environ, "VAR1": "but wait"}
    environment_dict = environment_recipe.as_dictionary(prev_environment=prev_environment)

    assert (
        environment_dict.get("VAR2") == "somethinglike thisbut waitbut waitthere is moreand more!"
    )


def test_brace_parameter_expansion() -> None:
    environment_recipe = parse_environment("VAR=${X}")

    environment_dict = environment_recipe.as_dictionary(prev_environment={"X": "y"})

    assert environment_dict == {"X": "y", "VAR": "y"}


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("${X:-default}", id="default-operator"),
        pytest.param("${é}", id="non-ascii-latin"),
        pytest.param("${变量}", id="non-ascii-cjk"),
        pytest.param("${10}", id="positional-beyond-9"),
    ],
)
def test_unsupported_parameter_expansion_is_rejected(value: str) -> None:
    environment_recipe = parse_environment(f'VAR="{value}"')

    with pytest.raises(ValueError, match="Unsupported parameter expansion"):
        environment_recipe.as_dictionary(prev_environment={"X": "y"})

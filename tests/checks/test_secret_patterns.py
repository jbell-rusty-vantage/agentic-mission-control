"""Defect: a form of token in `tools/quality/secret-patterns.toml` matches nothing of its form, or a
file name 7.3 names is not refused, so `secrets.committed` lets a secret be committed (02, 5.15
and 7.3; John's standing rule).

Each fake token is joined at run time from parts, so that this file holds no token of any form:
`secrets` reads every tracked file, this one among them. A row added to the data file without
its case here fails `test_every_form_has_its_case`.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
QUALITY = ROOT / "tools" / "quality"
sys.path.append(str(QUALITY))  # after the standard library: `secrets` is also its module's name

from _enforcer import Context, enforcer_command  # noqa: E402 (the enforcers' folder is no package)
from _tree import Tree  # noqa: E402


def load_enforcer() -> Any:
    spec = importlib.util.spec_from_file_location("secrets_enforcer", QUALITY / "secrets.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["secrets_enforcer"] = module
    spec.loader.exec_module(module)
    return module


ENFORCER = load_enforcer()
PATTERNS = ENFORCER.read_patterns(Tree(Context(root=ROOT, base=None, step=None)))

FAKES = {
    "github_token": "gh" + "p_" + "A1" * 18,
    "github_fine_grained_token": "github" + "_pat_" + "B2" * 30,
    "anthropic_key": "sk-" + "ant-" + "c3" * 16,
    "openai_key": "sk-" + "proj-" + "d4" * 10 + "T3Blbk" + "FJ" + "e5" * 10,
    "aws_access_key_id": "AK" + "IA" + "ABCDEFGH12345678",
    "linear_api_key": "lin" + "_api_" + "f6" * 20,
    "langsmith_key": "lsv2" + "_pt_" + "ab" * 16 + "_" + "cd" * 5,
    "slack_token": "xox" + "b-" + "1234567890",
    "google_api_key": "AI" + "za" + "G7" * 17 + "h",
    "tavily_key": "tv" + "ly-" + "i8" * 12,
}


def test_every_form_has_its_case() -> None:
    assert sorted(name for name, _ in PATTERNS) == sorted(FAKES)


@pytest.mark.parametrize("form", sorted(FAKES))
def test_a_token_of_each_form_is_refused(form: str) -> None:
    text = f"value = {FAKES[form]}\n"
    assert list(ENFORCER.judge_text(text, PATTERNS)) == [(1, f"a token of the form {form}")]


@pytest.mark.parametrize("form", sorted(FAKES))
def test_a_token_cut_short_is_not(form: str) -> None:
    """The form's length holds: a token cut to half its length is not judged one."""
    token = FAKES[form]
    assert list(ENFORCER.judge_text(f"value = {token[: len(token) // 2]}\n", PATTERNS)) == []


@pytest.mark.parametrize(
    "kind", ["", "RSA ", "EC ", "OPENSSH ", "ENCRYPTED ", "DSA "], ids=lambda k: k.strip() or "bare"
)
def test_a_private_key_block_is_refused(kind: str) -> None:
    block = "-----BEGIN " + kind + "PRIVATE" + " KEY-----"
    assert list(ENFORCER.judge_text(f"x\n{block}\n", PATTERNS)) == [(2, "a private key block")]


def test_the_waiting_list_and_the_plants_are_read(tmp_path: Path) -> None:
    """7.3: "Two enforcers skip nothing": a token on a waiting path and one under the plants'
    folder are both refused, by the enforcer run on a committed tree."""
    tree = tmp_path / "tree"
    files = {
        "tools/quality/waiting.toml": '[[waiting]]\npath = "old"\nstep = 2\nowner = "none"\n',
        "tools/quality/secret-patterns.toml": (QUALITY / "secret-patterns.toml").read_text("utf-8"),
        "old/settings.py": f"KEY = '{FAKES['github_token']}'\n",
        "tests/enforcers/x/y/planted.py": f"KEY = '{FAKES['tavily_key']}'\n",
    }
    for path, text in files.items():
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text, encoding="utf-8", newline="\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "--quiet"], ["add", "--all"]):
        subprocess.run(["git", "-C", str(tree), *args], env=env, check=True, capture_output=True)
    done = subprocess.run(
        enforcer_command("secrets", "--root", str(tree)),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    assert done.returncode == 1, done.stdout + done.stderr
    assert sorted(line.split(":")[1].strip() for line in done.stdout.splitlines()) == [
        "old/settings.py",
        "tests/enforcers/x/y/planted.py",
    ], done.stdout


@pytest.mark.parametrize(
    ("path", "judged"),
    [
        (".env", "a tracked .env file"),
        ("deployments/local/.env.local", "a tracked .env file"),
        (".env.example", None),
        ("docs/env.md", None),
        (".secrets/token.txt", "a tracked file under .secrets/"),
        ("deployments/local/.generated/local.env", "a tracked file under .generated/"),
        ("src/mission_control/generated/registry.json", None),
    ],
)
def test_the_file_names_of_7_3(path: str, judged: str | None) -> None:
    assert ENFORCER.judge_name(path) == judged

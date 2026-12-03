"""Defect: a later edit can inherit an exception authorized only for historical Step 1 contents."""

import hashlib
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/quality"))

import directives
from _enforcer import Context, EnforcerError
from _tree import Tree


def test_historical_disposition_expires_on_subsequent_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = Context(tmp_path, base=None, step=1)
    tree = Tree(ctx)
    git = ctx.run_git
    git("init", "--quiet")
    git("config", "user.name", "MCB-7")
    git("config", "user.email", "mcb7@example.invalid")
    git("config", "core.autocrlf", "false")
    git("commit", "--quiet", "--allow-empty", "-m", "Step 0")
    git("tag", "step-0")
    monkeypatch.setattr(directives, "HISTORICAL_BASE", git("rev-parse", "HEAD").strip())
    path = tmp_path / "target.py"
    path.write_bytes(b"x = 1\n")
    Path(tmp_path, directives.TABLE).write_text(
        '[[directive]]\nid = "SD-1"\nrule = "original"\nstate = "unenforced"\n'
    )
    git("add", ".")
    git("commit", "--quiet", "-m", "Historical source")
    monkeypatch.setattr(directives, "HISTORICAL_HEAD", git("rev-parse", "HEAD").strip())
    blob = git("rev-parse", "HEAD:target.py").strip()
    table = tmp_path / directives.HISTORICAL_TABLE
    table.parent.mkdir(parents=True)
    text = f"directive\tpath\tgit_blob\nSD-1\ttarget.py\t{blob}\n"
    table.write_bytes(text.encode())
    monkeypatch.setattr(directives, "HISTORICAL_DIGEST", hashlib.sha256(text.encode()).hexdigest())
    row = directives.Row("SD-1", "original", ("*.py",), "lint", "", "", "unenforced", "")
    matched = ["target.py"]
    assert not list(directives.check_touched(tree, [row], matched))
    assert list(directives.check_touched(tree, [row], ["other.py"]))
    for other in (replace(row, id="SD-2"), replace(row, rule="new rule")):
        assert list(directives.check_touched(tree, [other], matched))
    for context in (replace(ctx, step=None), replace(ctx, step=2), replace(ctx, base="step-0")):
        assert list(directives.check_touched(Tree(context), [row], matched))
    table.write_bytes((text + "extra").encode())
    with pytest.raises(EnforcerError, match="approved matches"):
        directives.historical_step_one_matches(tree)
    table.write_bytes(text.encode())
    git("update-index", "--assume-unchanged", "target.py")
    path.write_bytes(b"x = 2\n")
    assert list(directives.check_touched(tree, [row], matched))
    git("update-index", "--no-assume-unchanged", "target.py")
    git("add", "target.py")
    path.write_bytes(b"x = 1\n")
    assert list(directives.check_touched(tree, [row], matched))
    git("commit", "--quiet", "-m", "Change historical source")
    git("add", "target.py")
    git("commit", "--quiet", "-m", "Restore historical bytes")
    assert git("rev-parse", "HEAD:target.py").strip() == blob
    assert list(directives.check_touched(tree, [row], matched))

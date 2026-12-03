"""The one writer of `RELEASE` in `src/mission_control/release.py` (02, 9.6): standard library only,
so that `./dev cut release` (in the repository's environment) and `./dev gate`'s line 6 (in the
shim's interpreter) write it the same way.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RELEASE_FILE = ROOT / "src" / "mission_control" / "release.py"
RELEASE_LINE = re.compile(r'^RELEASE = "[^"]*"$', re.MULTILINE)

sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library: see _launch.py
from _enforcer import EnforcerError  # noqa: E402 (tools/quality is not a package)


def write_release(release: str) -> None:
    """`RELEASE` in `release.py`, the one assignment changed, the rest of the file as it is;
    EnforcerError when the file holds no one such line."""
    text = RELEASE_FILE.read_text(encoding="utf-8")
    written, count = RELEASE_LINE.subn(f'RELEASE = "{release}"', text)
    if count != 1:
        raise EnforcerError(f'{RELEASE_FILE.relative_to(ROOT)} holds no one line RELEASE = "..."')
    RELEASE_FILE.write_text(written, encoding="utf-8", newline="\n")

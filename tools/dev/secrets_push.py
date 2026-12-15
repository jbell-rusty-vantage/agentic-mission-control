"""Fill the tenant's secret store from the git-ignored `.env`, by the name map of
`deployments/local/secrets.toml`.

    ./dev secrets list [--profile P]
    ./dev secrets push [NAME]... [--replace] [--env-file F] [--map F] [--profile P]

`push` stores each mapped secret that the store lacks (`access_secret_put`, the owner's act,
through the API as every client does); `--replace` overwrites one already there. A value is read
from the env file only, sent once in the request body and never printed. Exit 0 when every asked
secret is stored or already present; 1 on a refusal or a variable missing from the env file; 3
when the stack does not answer or no profile is found.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.dev.runs import Client, NotReady, Refused, emit, open_client  # noqa: E402

MAP = ROOT / "deployments" / "local" / "secrets.toml"
ENV = ROOT / ".env"


def read_env(path: Path) -> dict[str, str]:
    """`KEY=VALUE` lines; `#` comments, `export ` and one pair of surrounding quotes dropped."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def import_secrets(
    client: Client,
    stored: dict[str, Any],
    mapping: dict[str, Any],
    env: dict[str, str],
    names: list[str],
    *,
    replace: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    """Import named tenant secrets from an already scoped source, returning names and hosts only."""
    report: list[dict[str, Any]] = []
    failed = False
    for name in names or sorted(mapping):
        entry = mapping[name]
        if name in stored and stored[name]["state"] == "active" and not replace:
            report.append({"name": name, "result": "present"})
            continue
        value = env.get(entry["env"], "")
        if not value:
            report.append({"name": name, "result": f"missing {entry['env']} in the env file"})
            failed = True
            continue
        hosts = list(entry["hosts"])
        reply = client.call("access_secret_put", {"name": name, "value": value, "hosts": hosts})
        report.append(
            {
                "name": name,
                "result": "created" if reply["created"] else "replaced",
                "from": entry["env"],
                "hosts": reply["hosts"],
            }
        )
    return report, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="./dev secrets")
    sub = parser.add_subparsers(dest="verb", required=True)
    p_list = sub.add_parser("list", help="the store's secret names, states and hosts")
    p_list.add_argument("--profile")
    push = sub.add_parser("push", help="store the mapped secrets from the env file")
    push.add_argument("names", nargs="*", help="only these secrets (default: every mapped one)")
    push.add_argument("--replace", action="store_true", help="overwrite a secret already stored")
    push.add_argument("--env-file", type=Path, default=ENV)
    push.add_argument("--map", type=Path, default=MAP)
    push.add_argument("--profile")
    args = parser.parse_args(argv)
    try:
        client = open_client(args.profile)
        stored = {s["name"]: s for s in client.call("access_secret_list", {})["secrets"]}
        if args.verb == "list":
            emit([{k: s[k] for k in ("name", "state", "hosts")} for s in stored.values()])
            return 0
        mapping = tomllib.loads(args.map.read_text(encoding="utf-8"))
        unknown = sorted(set(args.names) - set(mapping))
        if unknown:
            print(f"not in {args.map.name}: {', '.join(unknown)}", file=sys.stderr)
            return 2
        env = read_env(args.env_file)
        report, failed = import_secrets(
            client, stored, mapping, env, args.names, replace=args.replace
        )
        emit(report)
        return 1 if failed else 0
    except Refused as error:
        print(str(error), file=sys.stderr)
        return 1
    except NotReady as error:
        print(str(error), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

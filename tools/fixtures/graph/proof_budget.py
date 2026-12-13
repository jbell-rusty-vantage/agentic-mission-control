"""One local spending account across concurrent research runs, independent of MC test prices.

No credentials, input text or responses are written here. A lost reply keeps the full
reservation. Reopening the ledger can never reset the limit or clear pending requests.
"""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

# Local fixture accounting only. This database is independent of the MC login and schema.
_LEDGER_FILE = Path(__file__).with_name("proof_ledger.sql")
LEDGER = dict(
    section.split("\n", 1)
    for section in _LEDGER_FILE.read_text(encoding="utf-8").split("-- name: ")[1:]
)

NANO = 1_000_000_000


@dataclass(frozen=True)
class Price:
    provider: str
    input_nano: int
    output_nano: int
    reserve_nano: int


# Standard text only. No priority, batch, hosted tools, media or extended caching.
# Budget for the whole context window plus the bounded output before dispatch.
PRICES = {
    "gpt-4.1-mini-2025-04-14": Price("openai", 400, 1600, 600_000_000),
    "claude-haiku-4-5-20251001": Price("anthropic", 1000, 5000, 1_100_000_000),
    "text-embedding-3-small": Price("openai", 20, 0, 20_000_000),
}


class LimitReached(ValueError):
    pass


def initialize(path: Path, dollars: int) -> None:
    if type(dollars) is not int or not 1 <= dollars <= 30:
        raise ValueError("Choose an integer limit from 1 to 30 USD")
    path.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(LEDGER["initialize"])
        db.execute(LEDGER["ceiling"], (dollars * NANO,))


def connect(path: Path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)


def remaining(db):
    return db.execute(LEDGER["remaining"]).fetchone()[0]


def reserve(path: Path, model: str, digest: str) -> str:
    price = PRICES[model]
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if remaining(db) < price.reserve_nano:
            raise LimitReached("Insufficient funds for another worst-case call")
        key = uuid4().hex
        db.execute(
            LEDGER["reserve"],
            (key, model, price.reserve_nano, digest),
        )
    return key


def settle(path: Path, key: str, result: dict) -> None:
    usage = result.get("usage")
    if not isinstance(usage, dict):
        raise ValueError("Missing metered usage")
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(LEDGER["model"], (key,)).fetchone()
        if not row or row[0] != result.get("model"):
            raise ValueError("Wrong model or already settled")
        rate = PRICES[row[0]]
        inputs = usage.get("prompt_tokens")
        outputs = usage.get("completion_tokens", 0 if not rate.output_nano else None)
        if (
            type(inputs) is not int
            or inputs <= 0
            or type(outputs) is not int
            or not 0 <= outputs <= (4096 if rate.output_nano else 0)
            or inputs + outputs != usage.get("total_tokens")
        ):
            raise ValueError("Unverifiable usage")
        cost = inputs * rate.input_nano + outputs * rate.output_nano
        if cost > rate.reserve_nano:
            raise ValueError("Usage outside the quoted limits")
        db.execute(
            LEDGER["settle"],
            (inputs, outputs, cost, key),
        )


def summary(path: Path):
    with closing(connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        return {
            "unit": "nano-USD",
            "ceiling": db.execute(LEDGER["limit"]).fetchone()[0],
            "available": remaining(db),
            "usage": [dict(row) for row in db.execute(LEDGER["usage"])],
        }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--initialize-usd", type=int)
    args = parser.parse_args()
    if args.initialize_usd is not None:
        initialize(args.ledger, args.initialize_usd)
    print(json.dumps(summary(args.ledger), indent=2))

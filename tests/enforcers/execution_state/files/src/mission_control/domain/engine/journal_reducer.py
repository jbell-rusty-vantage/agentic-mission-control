from pathlib import Path


def save(state):
    Path("execution.json").write_text(state)

from pathlib import Path


def save(state):
    Path("execution.json").write_text(state)


def append(sink, key):
    sink.open("model_call", key)
    return Path("execution.json").open("a+b")

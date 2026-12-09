# The exit, the fifth process (specification 10, 7.8): `python -m mission_control.bootstrap.exit_process`.
# Built from the repository's root by `./dev up` (compose service `exit`, container `mc-exit`). The image
# holds Mission Control's package and its locked dependencies, and nothing of the tree's secrets: the
# authority, the secrets key and `exit.env` are given by compose at run time.
FROM python:3.13-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY packages ./packages
RUN uv sync --frozen --no-dev --no-install-project --no-editable

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable \
    && useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin mcexit

USER 10002:10002
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --retries=12 \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8081/healthz', timeout=2).status == 200 else 1)"]
ENTRYPOINT ["/app/.venv/bin/python", "-m", "mission_control.bootstrap.exit_process"]

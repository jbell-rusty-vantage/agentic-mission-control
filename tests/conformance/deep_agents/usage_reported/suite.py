"""Compare every recorded model call with the token totals declared by the script."""


def verify(calls, usages):
    for row, usage in zip(calls, usages, strict=True):
        assert (
            tuple(
                row.facts[k]
                for k in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cache_write_tokens",
                )
            )
            == usage
        )

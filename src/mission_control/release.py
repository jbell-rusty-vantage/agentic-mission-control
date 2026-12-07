"""The release this tree was built at, and the contract versions it serves (01, A8).

`./dev cut release` (02) writes `RELEASE`; a working tree that is not a cut release holds `dev`.
It is not a setting. A release serves a contract version `v` with
`CONTRACT_MIN <= v < CONTRACT_BELOW`, compared as triples of integers.
"""

RELEASE = "dev"
# Concurrent catalog puts require the fix in schema cut 1.1.1.
CONTRACT_MIN = (1, 1, 1)
CONTRACT_BELOW = (2, 0, 0)

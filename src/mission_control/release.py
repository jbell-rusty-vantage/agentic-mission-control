"""The release this tree was built at, and the contract versions it serves (01, A8).

`./dev cut release` (02) writes `RELEASE`; a working tree that is not a cut release holds `dev`.
It is not a setting. A release serves a contract version `v` with
`CONTRACT_MIN <= v < CONTRACT_BELOW`, compared as triples of integers.
"""

RELEASE = "dev"
# 2.1.0: every act passes its operation's name to the database, which spells none (U15).
CONTRACT_MIN = (2, 1, 0)
CONTRACT_BELOW = (3, 0, 0)

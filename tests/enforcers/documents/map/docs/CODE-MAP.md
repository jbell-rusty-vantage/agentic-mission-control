---
type: Code Map
title: Code map
description: Module responsibilities, implementation paths and executable checks.
tags: [implementation, code, tests, verification]
---
# Code map

Written by `./dev docs` from `.sdlc/modules.json`; never edited by hand (02, 5.2). One
section for each module that is built: its home first among its paths.

## Operation dispatcher

The one function every binder calls

- Specification: `01-architecture`
- Layer: application
- Paths: `src/mission_control/application/edge/operation_dispatcher.py`
- Tests: `tests/acceptance/test_01_architecture.py`
- Verify: `./dev check`, `./dev accept 01-architecture`

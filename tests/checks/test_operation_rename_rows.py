"""Defect: the database renames an operation to a name its spec does not publish, or misses one.

Contract 2.1.0's upgrade writes `operation_rename` and rewrites stored grants and staged acts from
the tuple `RENAMED_IN_2_1_0` (packages/mission-control-db-contract, upgrade.py). Every spec that
publishes today under an old name must appear there with its own name, and nothing else may, so
the stored grants name exactly the operations the application serves after the rename (U15).
"""

from mission_control.application.domains import DOMAINS
from mission_control_db_contract.upgrade import RENAMED_IN_2_1_0


def test_the_upgrade_renames_each_old_name_to_its_spec() -> None:
    # Decision 10 folds `check` into `workflow_compose`: a domain's `merged` holds each fold.
    from_specs = {
        (spec.today, spec.name) for domain in DOMAINS for spec in domain.specs if spec.today
    }
    from_specs |= {(old, new) for domain in DOMAINS for old, new in domain.merged.items()}
    assert set(RENAMED_IN_2_1_0) == from_specs
    old_names = [old for old, _ in RENAMED_IN_2_1_0]
    assert len(old_names) == len(set(old_names)), "an old name maps to two new ones"

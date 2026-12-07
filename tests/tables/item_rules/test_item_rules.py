import json
from itertools import pairwise
from pathlib import Path
from uuid import UUID

import pytest

from mission_control.domain.catalog.catalog_items import (
    ItemRefused,
    act_refusal,
    read_item_file,
    version_key,
)
from mission_control.domain.catalog.item_bodies import validate_body
from mission_control.domain.surface.edge_types import PrincipalId

CASES = sorted(Path(__file__).with_name("cases").glob("*.yaml"))


@pytest.mark.parametrize("path", CASES, ids=lambda path: path.stem)
def test_item_rule(path: Path) -> None:
    case = json.loads(path.read_text())
    if path.stem == "version_order":
        for group in case["ordered"]:
            keys = [version_key(version) for version in group]
            assert all(left < right for left, right in pairwise(keys))
        for value in case["refused"]:
            with pytest.raises(ValueError):
                version_key(value)
    elif case["group"] == "act":
        assert (
            act_refusal(
                case["act"],
                PrincipalId(UUID(int=case["subject"])),
                PrincipalId(UUID(int=2)),
                PrincipalId(UUID(int=1)),
            )
            == case["expected"]
        )
    elif case["group"] == "body":
        if "file_count" in case:
            case["item"]["body"]["files"] = {str(i): "" for i in range(case["file_count"])}
        item = read_item_file(json.dumps(case["item"]).encode())
        if "reason" in case:
            with pytest.raises(ItemRefused) as error:
                validate_body(item, case.get("production", False))
            assert (error.value.code, error.value.reason) == (
                case.get("code", "ITEM_BODY_INVALID"),
                case["reason"],
            )
            assert error.value.detail.get("pointer") == case.get("pointer")
        else:
            validate_body(item, False)
    else:
        data = (
            case["raw"] * case.get("repeat", 1)
            + case.get("suffix", "") * case.get("repeat_suffix", 0)
            + case.get("end", "")
        ).encode()
        if "reason" in case:
            with pytest.raises(ItemRefused) as error:
                read_item_file(data, path=case.get("path"))
            assert (error.value.code, error.value.reason) == ("ITEM_INVALID", case["reason"])
        else:
            item = read_item_file(data)
            assert (item.document.decode(), item.hash) == (case["document"], case["hash"])


@pytest.mark.parametrize("error", [ValueError, RecursionError])
def test_nested_skill_decoder_errors_keep_the_file_pointer(monkeypatch, error):
    from mission_control.domain.catalog import item_bodies

    case = json.loads((Path(__file__).with_name("cases") / "body_skill.yaml").read_bytes())
    item = read_item_file(json.dumps(case["item"]).encode())

    def fail_front_matter(data):
        raise error("nested YAML decoder failed")

    monkeypatch.setattr(item_bodies, "read_document", fail_front_matter)
    with pytest.raises(ItemRefused) as refused:
        validate_body(item, False)
    assert (refused.value.code, refused.value.reason, refused.value.detail["pointer"]) == (
        "ITEM_BODY_INVALID",
        "skill_file",
        "/files/SKILL.md",
    )

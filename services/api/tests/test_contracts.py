"""Round-trips every example JSON in CONTRACTS.md through cm.contracts ."""
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from cm import contracts as C

ROOT = Path(__file__).resolve().parents[3]
BLOCKS = re.findall(r"```json\n(.*?)```", (ROOT / "CONTRACTS.md").read_text(), re.S)
EXAMPLES = [json.loads(b) for b in BLOCKS]


def test_every_artifact_has_an_example():
    schemas = {e["schema"] for e in EXAMPLES}
    # board_graph is plain node_link_data in CONTRACTS.md §4 (no example block)
    assert set(C.SCHEMA_MODELS) - {"board_graph/v1"} <= schemas


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["schema"] for e in EXAMPLES])
def test_round_trip(example):
    model = C.parse_artifact(example)
    again = model.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert again == example


def test_unknown_field_never_has_a_value():
    with pytest.raises(ValidationError):
        C.F[str](value="PWM_OUT", status="unknown")
    with pytest.raises(ValidationError):
        C.F[str](status="known")
    with pytest.raises(ValidationError):
        C.F[str](value="x", status="known", candidates=["x", "y"])
    assert C.F[str](status="ambiguous", candidates=["BTN_MODE", "NC"]).value is None


def test_extra_fields_rejected():
    ex = next(e for e in EXAMPLES if e["schema"] == "spec/v1")
    with pytest.raises(ValidationError):
        C.parse_artifact({**ex, "evil": 1})


def test_rejected_plan_needs_reason():
    with pytest.raises(ValidationError):
        C.Plan(run_id="r", status="rejected")
    assert C.Plan(run_id="r", status="rejected", reason="D2 has no OC function").reason


def test_unknown_validation_code_rejected():
    with pytest.raises(ValidationError):
        C.Validation(errors=[C.Issue(code="MADE_UP", message="x")])


def test_pass_alias_serialises_as_pass():
    m = C.Metric(name="ncc", gate=">=0.98", method="x", **{"pass": True})
    assert m.dump()["pass"] is True

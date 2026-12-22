"""Step definitions for features/bpmn_exchange.feature (design note 110 §5): BPMN 2.0.2
export and import of the organisation's roles and steps."""

from xml.etree import ElementTree

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.bpmn import BPMN_NS, from_bpmn, to_bpmn
from habitat_core.organisation import Organisation

scenarios("bpmn_exchange.feature")

NS = {"bpmn": BPMN_NS}


class Ctx:
    def __init__(self) -> None:
        self.document: Organisation | None = None
        self.xml = ""
        self.back: Organisation | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        "an organisation whose retail unit has an intake step, a resolution after it and an "
        'approval when "{condition}"'
    )
)
def organisation(ctx: Ctx, condition: str) -> None:
    ctx.document = Organisation.model_validate(
        {
            "version": 0,
            "kind": "organisation",
            "objectives": {"disclosure": "You are talking to an AI agent."},
            "invariants": [
                "maker_is_not_checker", "human_path_on_every_case", "ai_disclosure",
                "checker_evidence_from_record",
            ],
            "units": {
                "retail": {
                    "roles": {
                        "intake": {"charter": "Identify the case", "agents": ["gus"],
                                   "tools": ["get_user_details"]},
                        "resolver": {"charter": "Resolve it", "agents": ["jun"], "tools": "all",
                                     "limits": {"refund_eur": 200}},
                        "approver": {"person": True},
                    },
                    "steps": [
                        {"id": "intake", "role": "intake"},
                        {"id": "resolve", "role": "resolver", "after": "intake"},
                        {"id": "approve", "role": "approver", "after": "resolve",
                         "when": condition, "packet": ["get_order_details"]},
                    ],
                    "capacity": {"approver": {"people": 2, "minutes_per_review": 8,
                                              "calendar": "office_hours"}},
                }
            },
        }
    )  # fmt: skip


@when("it is exported to BPMN and imported back")
def round_trip(ctx: Ctx) -> None:
    assert ctx.document is not None
    ctx.xml = to_bpmn(ctx.document)
    found = from_bpmn(ctx.xml, ctx.document)
    assert isinstance(found, Organisation), found
    ctx.back = found


@then("retail's roles and steps are equal to the document's")
def equal(ctx: Ctx) -> None:
    assert ctx.document is not None
    assert ctx.back is not None
    mine, theirs = ctx.document.units["retail"], ctx.back.units["retail"]
    assert mine.roles == theirs.roles
    assert mine.steps == theirs.steps


def tree(ctx: Ctx) -> ElementTree.Element:
    return ElementTree.fromstring(ctx.xml)


@then('the export has a lane per role, a task per step and a sequence flow per "after"')
def shape(ctx: Ctx) -> None:
    root = tree(ctx)
    (process,) = root.findall("bpmn:process", NS)
    lanes = {lane.get("name") for lane in process.findall("bpmn:laneSet/bpmn:lane", NS)}
    assert lanes == {"intake", "resolver", "approver"}
    tasks = {t.get("id") for t in process.findall("bpmn:task", NS)}
    assert tasks == {"retail.intake", "retail.resolve", "retail.approve"}
    flows = process.findall("bpmn:sequenceFlow", NS)
    targets = {f.get("targetRef") for f in flows}
    assert {"retail.resolve"} <= targets


@then(
    parsers.parse('an exclusive gateway with the condition "{condition}" comes before the approval')
)
def gateway(ctx: Ctx, condition: str) -> None:
    process = tree(ctx).find("bpmn:process", NS)
    assert process is not None
    (gate,) = process.findall("bpmn:exclusiveGateway", NS)
    into = [
        f
        for f in process.findall("bpmn:sequenceFlow", NS)
        if f.get("targetRef") == "retail.approve"
    ]
    assert [f.get("sourceRef") for f in into] == [gate.get("id")]
    expression = into[0].find("bpmn:conditionExpression", NS)
    assert expression is not None
    assert expression.text == condition


@then("the approval's packet appears as a data object it reads")
def packet(ctx: Ctx) -> None:
    process = tree(ctx).find("bpmn:process", NS)
    assert process is not None
    objects = {o.get("id"): o.get("name") for o in process.findall("bpmn:dataObjectReference", NS)}
    task = next(t for t in process.findall("bpmn:task", NS) if t.get("id") == "retail.approve")
    sources = [
        a.findtext("bpmn:sourceRef", namespaces=NS)
        for a in task.findall("bpmn:dataInputAssociation", NS)
    ]
    assert [objects[s] for s in sources if s] == ["get_order_details"]

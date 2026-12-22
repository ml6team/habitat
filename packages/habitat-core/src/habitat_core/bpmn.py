"""BPMN 2.0.2 exchange for the organisation's roles and steps (design note 110 §5). Pure.

One `process` per unit, a `lane` per role, a `task` per step, a `sequenceFlow` per `after`,
an `exclusiveGateway` before a step with a `when` (the condition on the flow out of it), and
each packet read as a `dataObjectReference` the task reads through a `dataInputAssociation`.
A role's charter, agents, tools and limits ride in a Habitat extension on its lane, so the
round trip is exact; a lane without it imports as an agent role named by the lane.
"""

from xml.etree import ElementTree as ET

from .organisation import Organisation, Role, Step, Unit
from .problems import Problem

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
HABITAT_NS = "https://habitat.dev/bpmn/organisation"
_B = f"{{{BPMN_NS}}}"
_H = f"{{{HABITAT_NS}}}"

ET.register_namespace("bpmn", BPMN_NS)
ET.register_namespace("habitat", HABITAT_NS)


def _role_extension(lane: ET.Element, role: Role) -> None:
    extension = ET.SubElement(ET.SubElement(lane, f"{_B}extensionElements"), f"{_H}role")
    if role.person:
        extension.set("person", "true")
        return
    extension.set("charter", role.charter)
    extension.set("agents", ",".join(role.agents))
    extension.set("tools", "all" if isinstance(role.tools, str) else ",".join(role.tools))
    for name, value in sorted(role.limits.items()):
        ET.SubElement(extension, f"{_H}limit", {"name": name, "value": repr(value)})


def _process(name: str, unit: Unit) -> ET.Element:
    process = ET.Element(f"{_B}process", {"id": name, "name": name, "isExecutable": "false"})
    lanes = ET.SubElement(process, f"{_B}laneSet", {"id": f"{name}.lanes"})
    for role_name, role in unit.roles.items():
        lane = ET.SubElement(
            lanes, f"{_B}lane", {"id": f"{name}.lane.{role_name}", "name": role_name}
        )
        _role_extension(lane, role)
        for step in unit.steps:
            if step.role == role_name:
                ET.SubElement(lane, f"{_B}flowNodeRef").text = f"{name}.{step.id}"
    objects: dict[str, str] = {}
    for step in unit.steps:
        for read in step.packet:
            if read not in objects:
                objects[read] = f"{name}.data.{read}"
                ET.SubElement(
                    process, f"{_B}dataObjectReference", {"id": objects[read], "name": read}
                )
    for step in unit.steps:
        task = ET.SubElement(process, f"{_B}task", {"id": f"{name}.{step.id}", "name": step.id})
        for index, read in enumerate(step.packet):
            association = ET.SubElement(
                task, f"{_B}dataInputAssociation", {"id": f"{name}.{step.id}.in.{index}"}
            )
            ET.SubElement(association, f"{_B}sourceRef").text = objects[read]
    for step in unit.steps:
        target = f"{name}.{step.id}"
        source = f"{name}.{step.after}" if step.after is not None else None
        if step.when is not None:
            gate = f"{target}.gate"
            ET.SubElement(process, f"{_B}exclusiveGateway", {"id": gate})
            if source is not None:
                ET.SubElement(
                    process, f"{_B}sequenceFlow",
                    {"id": f"{gate}.in", "sourceRef": source, "targetRef": gate},
                )  # fmt: skip
            flow = ET.SubElement(
                process, f"{_B}sequenceFlow",
                {"id": f"{target}.flow", "sourceRef": gate, "targetRef": target},
            )  # fmt: skip
            ET.SubElement(flow, f"{_B}conditionExpression").text = step.when
        elif source is not None:
            ET.SubElement(
                process, f"{_B}sequenceFlow",
                {"id": f"{target}.flow", "sourceRef": source, "targetRef": target},
            )  # fmt: skip
    return process


def to_bpmn(document: Organisation) -> str:
    """B110.6: the document's roles and steps, one process per unit."""
    definitions = ET.Element(
        f"{_B}definitions", {"id": "organisation", "targetNamespace": HABITAT_NS}
    )
    for name, unit in document.units.items():
        definitions.append(_process(name, unit))
    return ET.tostring(definitions, encoding="unicode")


def _role(lane: ET.Element) -> Role:
    extension = lane.find(f"{_B}extensionElements/{_H}role")
    if extension is None:
        return Role(charter=lane.get("name", ""))
    if extension.get("person") == "true":
        return Role(person=True)
    tools = extension.get("tools", "all")
    agents = extension.get("agents", "")
    return Role(
        charter=extension.get("charter", ""),
        agents=tuple(a for a in agents.split(",") if a),
        tools="all" if tools == "all" else tuple(t for t in tools.split(",") if t),
        limits={
            limit.get("name", ""): float(limit.get("value", "0"))
            for limit in extension.findall(f"{_H}limit")
        },
    )


def _unit(process: ET.Element) -> Unit:
    name = process.get("id", "")
    prefix = f"{name}."
    roles: dict[str, Role] = {}
    owner: dict[str, str] = {}
    for lane in process.findall(f"{_B}laneSet/{_B}lane"):
        role_name = lane.get("name", "")
        roles[role_name] = _role(lane)
        for ref in lane.findall(f"{_B}flowNodeRef"):
            owner[ref.text or ""] = role_name
    objects = {
        o.get("id", ""): o.get("name", "") for o in process.findall(f"{_B}dataObjectReference")
    }
    flows = process.findall(f"{_B}sequenceFlow")
    into = {f.get("targetRef", ""): f for f in flows}
    gateways = {g.get("id", "") for g in process.findall(f"{_B}exclusiveGateway")}
    steps: list[Step] = []
    for task in process.findall(f"{_B}task"):
        task_id = task.get("id", "")
        flow = into.get(task_id)
        source = flow.get("sourceRef") if flow is not None else None
        when = flow.findtext(f"{_B}conditionExpression") if flow is not None else None
        if source in gateways:
            upstream = into.get(source or "")
            source = upstream.get("sourceRef") if upstream is not None else None
        steps.append(
            Step(
                id=task.get("name", task_id.removeprefix(prefix)),
                role=owner.get(task_id, ""),
                after=source.removeprefix(prefix) if source else None,
                when=when,
                packet=tuple(
                    objects.get(a.findtext(f"{_B}sourceRef") or "", "")
                    for a in task.findall(f"{_B}dataInputAssociation")
                ),
            )
        )
    return Unit(roles=roles, steps=tuple(steps))


def from_bpmn(text: str, base: Organisation) -> Organisation | Problem:
    """B110.6: the roles and steps of each process replace its unit's in `base`; the other
    sections (people's) stay as they are."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        return Problem(code="invalid_bpmn", message=str(error))
    units = dict(base.units)
    for process in root.findall(f"{_B}process"):
        found = _unit(process)
        name = process.get("id", "")
        existing = units.get(name)
        units[name] = (
            existing.model_copy(update={"roles": found.roles, "steps": found.steps})
            if existing is not None
            else found
        )
    return base.model_copy(update={"units": units})

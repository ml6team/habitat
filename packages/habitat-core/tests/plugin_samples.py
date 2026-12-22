"""The workspace's version 2 plugins and small sources for the protocol's rules (notes 108, 109)."""

import json
from pathlib import Path

from habitat_core.plugin_kinds import Manifest
from habitat_core.plugins import Plugin, plugin_from_source

PLUGINS = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo" / "plugins"


def workspace_plugin(name: str) -> Plugin:
    source = (PLUGINS / f"{name}.py").read_text(encoding="utf-8")
    manifest = Manifest.model_validate(
        json.loads((PLUGINS / f"{name}.manifest.json").read_text(encoding="utf-8"))
    )
    found = plugin_from_source(name, source, manifest)
    assert isinstance(found, Plugin), found
    return found


def v2(name: str, source: str, manifest: dict[str, object]) -> Plugin:
    found = plugin_from_source(name, source, Manifest.model_validate(manifest))
    assert isinstance(found, Plugin), found
    return found


GUARD_SOURCE = """
def on_call(event, state):
    return None
"""

COMPOSITE_SOURCE = """
def tools():
    return [{"name": "find_order", "description": "Find.", "parameters": {"type": "object"}}]


def run(event, state, broker):
    first = broker.call("find_user_id_by_email", {"email": event["arguments"]["email"]})
    second = broker.call("get_order_details", {"order_id": event["arguments"]["order_id"]})
    return {"content": first["content"] + second["content"]}
"""

FIND_ORDER_TOOL = {
    "name": "find_order",
    "description": "Find.",
    "parameters": {"type": "object"},
    "effect": "read",
}

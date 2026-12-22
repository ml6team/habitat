"""The artefact store: content-addressed files shared by every run (design note 020).

`ArtefactStore` is the port; `FileArtefactStore` writes `<dir>/<hex>.json` holding kind,
level and content, and refuses on read a file whose content does not hash to its name.
"""

import json
from pathlib import Path
from typing import Protocol

from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json
from habitat_core.context import CONTEXT_KIND, AgentContext, context_content, context_id
from habitat_core.harness import HARNESS_KIND, HarnessProfile, profile_content, profile_id
from habitat_core.improvers import (
    IMPROVER_CONFIG_KIND,
    ImproverConfig,
    config_content,
    config_from_content,
    config_level,
    improver_config_id,
)
from habitat_core.plugins import PLUGIN_KIND, Plugin, plugin_content, plugin_id
from pydantic import BaseModel, ConfigDict, ValidationError


class StoredArtefact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str
    level: int
    content: str


class ArtefactError(Exception):
    pass


class ArtefactStore(Protocol):
    def put(self, kind: str, level: int, content: str) -> str: ...
    def get(self, artefact: str) -> StoredArtefact | None: ...


def _name(artefact: str) -> str:
    hex_digest = artefact.removeprefix("sha256:")
    if len(hex_digest) != 64 or any(c not in "0123456789abcdef" for c in hex_digest):
        raise ArtefactError(f"not an artefact id: {artefact!r}")
    return f"{hex_digest}.json"


class FileArtefactStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def put(self, kind: str, level: int, content: str) -> str:
        found = artifact_id(kind, level, content)
        path = self.directory / _name(found)
        if not path.is_file():
            self.directory.mkdir(parents=True, exist_ok=True)
            stored = StoredArtefact(kind=kind, level=level, content=content)
            path.write_text(canonical_json(stored.model_dump(mode="json")), encoding="utf-8")
        return found

    def get(self, artefact: str) -> StoredArtefact | None:
        path = self.directory / _name(artefact)
        if not path.is_file():
            return None
        try:
            stored = StoredArtefact.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as error:
            raise ArtefactError(f"{path.name}: not an artefact") from error
        if artifact_id(stored.kind, stored.level, stored.content) != artefact:
            raise ArtefactError(f"{path.name}: content does not match its name")
        return stored


def put_context(store: ArtefactStore, context: AgentContext) -> str:
    found = store.put(CONTEXT_KIND, 0, context_content(context))
    assert found == context_id(context)
    return found


def get_context(store: ArtefactStore, artefact: str) -> AgentContext:
    stored = store.get(artefact)
    if stored is None:
        raise ArtefactError(f"artefact {artefact} is not in the store")
    if stored.kind != CONTEXT_KIND:
        raise ArtefactError(f"artefact {artefact} is a {stored.kind}, not a context")
    return AgentContext.model_validate(json.loads(stored.content))


def put_profile(store: ArtefactStore, profile: HarnessProfile) -> str:
    found = store.put(HARNESS_KIND, 0, profile_content(profile))
    assert found == profile_id(profile)
    return found


def get_profile(store: ArtefactStore, artefact: str) -> HarnessProfile:
    stored = store.get(artefact)
    if stored is None:
        raise ArtefactError(f"artefact {artefact} is not in the store")
    if stored.kind != HARNESS_KIND:
        raise ArtefactError(f"artefact {artefact} is a {stored.kind}, not a harness profile")
    return HarnessProfile.model_validate(json.loads(stored.content))


def put_plugin(store: ArtefactStore, plugin: Plugin) -> str:
    """A plugin's content in the store (design note 051)."""
    found = store.put(PLUGIN_KIND, 0, plugin_content(plugin))
    assert found == plugin_id(plugin)
    return found


def get_plugin(store: ArtefactStore, artefact: str) -> Plugin:
    stored = store.get(artefact)
    if stored is None:
        raise ArtefactError(f"artefact {artefact} is not in the store")
    if stored.kind != PLUGIN_KIND:
        raise ArtefactError(f"artefact {artefact} is a {stored.kind}, not a plugin")
    return Plugin.model_validate(json.loads(stored.content))


def put_config(store: ArtefactStore, config: ImproverConfig) -> str:
    """An improver config (design note 048): level 1, or 2 for the meta-improver's own."""
    found = store.put(IMPROVER_CONFIG_KIND, config_level(config.kind), config_content(config))
    assert found == improver_config_id(config)
    return found


def get_config(store: ArtefactStore, artefact: str) -> ImproverConfig:
    stored = store.get(artefact)
    if stored is None:
        raise ArtefactError(f"artefact {artefact} is not in the store")
    if stored.kind != IMPROVER_CONFIG_KIND:
        raise ArtefactError(f"artefact {artefact} is a {stored.kind}, not an improver config")
    return config_from_content(stored.content)

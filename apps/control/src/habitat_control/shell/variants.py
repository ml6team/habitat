"""Variants in the artefact store (note 027). Note 102 removed the implicit curriculum: a
round trains on variants only when its caller passes them."""

import json

from habitat_core.environment import ENVIRONMENT_KIND, EnvVariant

from habitat_control.shell.artefacts import ArtefactError, ArtefactStore


def get_variant(store: ArtefactStore, artefact: str) -> EnvVariant:
    stored = store.get(artefact)
    if stored is None:
        raise ArtefactError(f"artefact {artefact} is not in the store")
    if stored.kind != ENVIRONMENT_KIND:
        raise ArtefactError(f"artefact {artefact} is a {stored.kind}, not an environment")
    return EnvVariant.model_validate(json.loads(stored.content))

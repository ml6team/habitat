"""The files `habitat init` writes (design note 017). Pure: templates in, files out."""

from collections.abc import Mapping

PACK_TOKEN = "{{library_pack}}"
NAME_TOKEN = "name: my_workspace"


def scaffold(templates: Mapping[str, str], library_pack: str, name: str) -> dict[str, str]:
    """Fill the templates: where the example pack is, relative to the new workspace, and
    the workspace's name (an identifier)."""
    identifier = "".join(c if c.isalnum() else "_" for c in name.lower()).strip("_") or "workspace"
    if not identifier[0].isalpha():
        identifier = f"w_{identifier}"
    return {
        path: text.replace(PACK_TOKEN, library_pack).replace(NAME_TOKEN, f"name: {identifier}")
        for path, text in templates.items()
    }

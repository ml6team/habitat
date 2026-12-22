"""τ logs every tool response at DEBUG through loguru, whole databases included. Keep its
warnings and errors only, unless HABITAT_TAU_LOG asks for another level."""

import sys
from collections.abc import Mapping

from loguru import logger


def quieten_tau(environ: Mapping[str, str]) -> None:
    logger.remove()
    logger.add(sys.stderr, level=environ.get("HABITAT_TAU_LOG", "WARNING"))

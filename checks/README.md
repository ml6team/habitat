# Repository checks

Tests that span projects: the conventions of design note 000 (`features/repository_conventions.feature`) and the compose trust zones of design note 009 (`features/containers.feature`). They parse files; the `docker`-marked scenarios need a running engine.

    cd checks && uv run pytest

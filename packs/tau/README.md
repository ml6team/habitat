# habitat-pack-tau

The reference pack: four fictional businesses from Sierra Research's [τ²-bench](https://github.com/sierra-research/tau2-bench) (MIT) at tag `v2.0.0`, as Habitat environments, simulated customers and evaluation suites (design note 012).

| Domain | Department in the reference workspace |
|---|---|
| `retail` | Web shop customer service |
| `telecom` | Mobile provider technical support |
| `airline` | Airline reservations |
| `banking_knowledge` | Bank customer service |

τ's data is not vendored: set `TAU2_DATA_DIR` to the `data` folder of a clone at the pinned tag (`make tau` clones it into `.vendor/tau2-bench`). Options: `banking_retrieval` (default `bm25_grep`; offline variants only).

Tests that need the clone carry the `tau` marker: `TAU2_DATA_DIR=... uv run pytest -m tau`.

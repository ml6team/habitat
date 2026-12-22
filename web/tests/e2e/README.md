The end-to-end scenarios, run by `make e2e` (`playwright.config.ts`). `HABITAT_E2E_PORT_OFFSET` moves every port.

- **The map** (design note 146, `b146_*`, project `map`): against `habitat replay` of recorded runs. The old frontend's scenarios were withdrawn with it; the old interface is at the tag `frontend-v0`.
- **The workbench** (design note 147, `b147_*`, project `workbench`): against `habitat replay` of the fixture export `tests/fixtures/workbench/experiment` with the commerce demo's workspace, which serves every projection of note 150 §6. `workbench.ts` holds the helpers.

A workbench scenario reads what it expects from the recorded responses in `tests/fixtures/workbench/responses`: the same projections' answers, written by `apps/control/tests/write_workbench_responses.py`. It answers a route itself (`serve(page, { ... })`) only for a case the fixture lacks: sealed counts, a case not verified, no trace record, a tool the policy does not name, a session still playing, live requests and their answers, a named answerer, an honesty label. The export holds no verification map, so the replay answers 404 on the verification change and no `people` on the experiment; the scenarios of B147.11 and B147.21 answer those two from the recorded responses, which the writer makes with the two maps held in memory.

`b147_stills.spec.ts` writes stills of each page as the replay serves it into `test-results/capture/workbench/` (gitignored).

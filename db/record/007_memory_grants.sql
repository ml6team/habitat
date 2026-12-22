-- Design note 159 "How step 3 is built": what the `memory` server's `report` adds to the
-- tracker's grants (B159.71). A report's figures are the measures the `metrics` server
-- computes, and the `memory` server computes them with the same statements in its own
-- process, as the environment's tracker role. Those statements read four of the contract's
-- views in each partition's schema: `steps`, `cases`, `spans` and `interactions`.
--
-- The tracker reads them only through the server's code, which returns counts and figures
-- and no row: the `memory` server offers no free query, and no tool of it takes a statement,
-- a case or a run (B159.71). The other views (`outcomes`, `organisation`, `changes`) stay
-- closed to it.
GRANT USAGE ON SCHEMA analysis, analysis_held_out TO :"tracker";
GRANT SELECT ON
  analysis.steps, analysis.cases, analysis.spans, analysis.interactions,
  analysis_held_out.steps, analysis_held_out.cases, analysis_held_out.spans,
  analysis_held_out.interactions
  TO :"tracker";

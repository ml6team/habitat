# layers-commerce-workstation, seed 2

Learning loop 3: Dev, the Airline

Why this agent: Dev has the most located failures (3)

Its start: 0 of 3 journeys passed, 1 of 7 visits; 2 hand-overs, 0 misroutes; 0.0 min wall time

- Shopping trip: fail, 0 of 2 visits; failed at retail: jun (missing write), airline: dev (tool error)

- Cancelled trip: fail, 1 of 3 visits; failed at airline: dev (wrong write), banking_knowledge: fatima (missing write)

- Travel abroad: fail, 0 of 2 visits; failed at airline: dev (transfer), telecom: kai (missing write)

the models step, Gemma 4 E4B, low reasoning: not adopted; no gain: faster, but no canary to show it is as right; won 0, lost 0 of 30 paired asks at 3 failure points and 0 canaries, p = 1.000; fixed 0, broke none; 54.0 s a decision against 58.2, not faster (p = 0.100)

the models step, Gemma 4 E4B, no reasoning: not adopted; positive, better at its decisions: won 7, lost 0 of 30 paired asks at 3 failure points and 0 canaries, p = 0.008; fixed 1, broke none; 28.7 s a decision against 58.2, faster (p = 0.049)

the models step, Qwen3.5 2B, low reasoning: adopted; positive, better at its decisions: won 12, lost 0 of 30 paired asks at 3 failure points and 0 canaries, p < 0.001; fixed 1, broke none; 73.0 s a decision against 58.2, not faster (p = 0.997)

the models step, Qwen3.5 4B, no reasoning: not adopted; no gain: faster, but no canary to show it is as right; won 0, lost 0 of 30 paired asks at 3 failure points and 0 canaries, p = 1.000; fixed 0, broke none; 43.2 s a decision against 58.2, faster (p < 0.001)

the context step, new resolve instructions: not adopted; no gain: won 7, lost 3 of 30 paired asks at 3 failure points and 0 canaries, p = 0.172; fixed 1, broke none

the harness step, new harness settings: adopted; positive, better at its decisions: won 7, lost 1 of 30 paired asks at 3 failure points and 0 canaries, p = 0.035; fixed 1, broke none; 34.5 s a decision against 31.6, not faster (p = 0.428)

the environment step, a reshaped curriculum and its instructions: not adopted; refused before its screen: the search found no variant in the band of learnability

The run of the processes after it: 0 of 3 journeys passed, 2 of 7 visits; 2 hand-overs, 0 misroutes; 37.3 min wall time

- Shopping trip: fail, 1 of 2 visits; failed at airline: dev (missing write)

- Cancelled trip: fail, 0 of 3 visits; failed at airline: dev (transfer), retail: lena (tool error), banking_knowledge: fatima (wrong write)

- Travel abroad: fail, 1 of 2 visits; failed at airline: dev (missing write)

- the screen's prediction for step 2 at airline (wrong write): failed elsewhere

- the screen's prediction for step 2 at airline (transfer): failed elsewhere

- the screen's prediction for step 5 at airline (wrong write): failed elsewhere

- the screen's prediction for step 5 at airline (transfer): failed elsewhere

Finding: Learning loop 3: Dev, the Airline: Dev had 3 located failures in its start. The models step: Qwen3.5 2B, low reasoning, adopted; positive, better at its decisions: won 12, lost 0 of 30 paired asks at 3 failure points and 0 canaries, p < 0.001; fixed 1, broke none; 73.0 s a decision against 58.2, not faster (p = 0.997). The context step: new resolve instructions, not adopted; no gain: won 7, lost 3 of 30 paired asks at 3 failure points and 0 canaries, p = 0.172; fixed 1, broke none. The harness step: new harness settings, adopted; positive, better at its decisions: won 7, lost 1 of 30 paired asks at 3 failure points and 0 canaries, p = 0.035; fixed 1, broke none; 34.5 s a decision against 31.6, not faster (p = 0.428). The environment step: nothing proposed (refused before its screen: the search found no variant in the band of learnability). In the run of the processes after it, the shopping trip failed again; the cancelled trip failed again; travel abroad failed again.


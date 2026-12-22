# layers-commerce-workstation, seed 1

Learning loop 2: Fatima, the Bank

Why this agent: Fatima has the most located failures (1), and the most seconds a visit of the agents tied at 1

Its start: 1 of 3 journeys passed, 4 of 7 visits; 2 hand-overs, 0 misroutes; 0.0 min wall time

- Shopping trip: pass, 2 of 2 visits, 23.4 min to resolution

- Cancelled trip: fail, 1 of 3 visits; failed at airline: dev (wrong write), banking_knowledge: fatima (wrong write)

- Travel abroad: fail, 1 of 2 visits; failed at telecom: kai (transfer)

the models step, Gemma 4 E4B, low reasoning: not adopted; positive, as right and faster: won 10, lost 6 of 20 paired asks at 1 failure point and 1 canary, p = 0.227; fixed 1, broke 1; 86.9 s a decision against 113.8, faster (p < 0.001)

the models step, Gemma 4 E4B, no reasoning: not adopted; positive, as right and faster: won 10, lost 6 of 20 paired asks at 1 failure point and 1 canary, p = 0.227; fixed 1, broke 1; 32.4 s a decision against 113.8, faster (p < 0.001)

the models step, Qwen3.5 2B, low reasoning: not adopted; no gain: won 10, lost 6 of 20 paired asks at 1 failure point and 1 canary, p = 0.227; fixed 1, broke 1; 121.3 s a decision against 113.8, not faster (p = 0.868)

the models step, Qwen3.5 4B, no reasoning: adopted; positive, as right and faster: won 11, lost 6 of 20 paired asks at 1 failure point and 1 canary, p = 0.166; fixed 1, broke 1; 36.3 s a decision against 113.8, faster (p < 0.001)

the context step, a new playbook: adopted; positive, better at its decisions: won 7, lost 1 of 20 paired asks at 1 failure point and 1 canary, p = 0.035; fixed 1, broke none

the harness step, new harness settings: adopted; positive, as right and faster: won 7, lost 3 of 20 paired asks at 1 failure point and 1 canary, p = 0.172; fixed 1, broke none; 21.5 s a decision against 34.3, faster (p = 0.006)

the environment step, a reshaped curriculum and its instructions: not adopted; refused before its screen: the search found no variant in the band of learnability

The run of the processes after it: 0 of 3 journeys passed, 1 of 7 visits; 2 hand-overs, 0 misroutes; 46.3 min wall time

- Shopping trip: fail, 0 of 2 visits; failed at retail: jun (missing write), airline: dev (tool error)

- Cancelled trip: fail, 1 of 3 visits; failed at airline: dev (wrong write), banking_knowledge: fatima (missing write)

- Travel abroad: fail, 0 of 2 visits; failed at airline: dev (transfer), telecom: kai (missing write)

- the screen's prediction for step 3 at banking_knowledge (wrong write): failed elsewhere

- the screen's prediction for step 4 at banking_knowledge (wrong write): failed elsewhere

- the screen's prediction for step 5 at banking_knowledge (wrong write): failed elsewhere

Finding: Learning loop 2: Fatima, the Bank: Fatima had 1 located failure in its start. The models step: Qwen3.5 4B, no reasoning, adopted; positive, as right and faster: won 11, lost 6 of 20 paired asks at 1 failure point and 1 canary, p = 0.166; fixed 1, broke 1; 36.3 s a decision against 113.8, faster (p < 0.001). The context step: a new playbook, adopted; positive, better at its decisions: won 7, lost 1 of 20 paired asks at 1 failure point and 1 canary, p = 0.035; fixed 1, broke none. The harness step: new harness settings, adopted; positive, as right and faster: won 7, lost 3 of 20 paired asks at 1 failure point and 1 canary, p = 0.172; fixed 1, broke none; 21.5 s a decision against 34.3, faster (p = 0.006). The environment step: nothing proposed (refused before its screen: the search found no variant in the band of learnability). In the run of the processes after it, the shopping trip failed, against passed before; the cancelled trip failed again; travel abroad failed again.


# layers-commerce-workstation, seed 0

Learning loop 1: Dev, the Airline

Why this agent: Dev has the most located failures (2)

Its start: 0 of 3 journeys passed, 2 of 7 visits; 2 hand-overs, 0 misroutes; 0.0 min wall time

- Shopping trip: fail, 1 of 2 visits; failed at airline: dev (tool error)

- Cancelled trip: fail, 0 of 3 visits; failed at airline: dev (wrong write), retail: lena (tool error), banking_knowledge: fatima (transfer)

- Travel abroad: fail, 1 of 2 visits; failed at telecom: kai (transfer)

the models step, Gemma 4 E4B, low reasoning: not adopted; worse, wrong more often at its decisions (p = 0.017): won 6, lost 17 of 40 paired asks at 2 failure points and 2 canaries, p = 0.995; fixed 0, broke 1; 53.3 s a decision against 63.0, faster (p = 0.001)

the models step, Gemma 4 E4B, no reasoning: not adopted; worse, wrong more often at its decisions (p < 0.001): won 0, lost 23 of 40 paired asks at 2 failure points and 2 canaries, p = 1.000; fixed 0, broke 2; 10.6 s a decision against 63.0, faster (p < 0.001)

the models step, Qwen3.5 2B, low reasoning: not adopted; worse, wrong more often at its decisions (p < 0.001): won 2, lost 18 of 40 paired asks at 2 failure points and 2 canaries, p = 1.000; fixed 0, broke 2; 60.6 s a decision against 63.0, faster (p = 0.040)

the models step, Qwen3.5 4B, no reasoning: not adopted; worse, wrong more often at its decisions (p < 0.001): won 1, lost 14 of 40 paired asks at 2 failure points and 2 canaries, p = 1.000; fixed 1, broke 2; 17.9 s a decision against 63.0, faster (p < 0.001)

the context step, new resolve instructions: adopted; positive, better at its decisions: won 8, lost 1 of 40 paired asks at 2 failure points and 2 canaries, p = 0.020; fixed 1, broke none

the harness step, a plugin the model wrote: not adopted; refused before its screen: the coding agent submitted nothing in 8 of 8 turns (wrote draft/fix_payment_logic/manifest.json (197 characters))

the environment step, a reshaped curriculum and its instructions: not adopted; refused before its screen: the search found no variant in the band of learnability

The run of the processes after it: 1 of 3 journeys passed, 4 of 7 visits; 2 hand-overs, 0 misroutes; 37.6 min wall time

- Shopping trip: pass, 2 of 2 visits, 23.4 min to resolution

- Cancelled trip: fail, 1 of 3 visits; failed at airline: dev (wrong write), banking_knowledge: fatima (wrong write)

- Travel abroad: fail, 1 of 2 visits; failed at telecom: kai (transfer)

- the screen's prediction for step 4 at airline (wrong write): failed again

Finding: Learning loop 1: Dev, the Airline: Dev had 2 located failures in its start. The models step: Gemma 4 E4B, low reasoning, not adopted; worse, wrong more often at its decisions (p = 0.017): won 6, lost 17 of 40 paired asks at 2 failure points and 2 canaries, p = 0.995; fixed 0, broke 1; 53.3 s a decision against 63.0, faster (p = 0.001). The context step: new resolve instructions, adopted; positive, better at its decisions: won 8, lost 1 of 40 paired asks at 2 failure points and 2 canaries, p = 0.020; fixed 1, broke none. The harness step: a plugin the model wrote. The environment step: a reshaped curriculum and its instructions. In the run of the processes after it, the shopping trip passed, against failed before; the cancelled trip failed again; travel abroad failed again.


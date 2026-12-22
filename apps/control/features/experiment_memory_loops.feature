Feature: Learning loops that remember, shortlist their models and stop when no agent is open
  Each loop folds the experiment memory the loop before it left and appends its own. An
  agent's first loop screens only the planner's shortlist of the catalogue and settles the
  model whatever it finds; later loops record it as settled. Every loop then has the context,
  harness and environment steps, each proposing a change. The chain stops when no agent is
  open, or before the deadline, never for loops that adopted nothing; then the final checkpoint
  plays. A lab runner that cannot answer ends its step, not the night. Design note 144 as its
  §9 amends it, on the synthetic world.

  Scenario: B144.1 A shortlist the planner names invalidly falls back to the fixed one, recorded as such
    Given a chain of memory loops where a context change for Jun helps a lot and the planner shortlists nemo-9b and qwen4b-low
    When it runs 1 memory loop on the synthetic world
    Then Jun's shortlist is the fixed one, saying the planner named no valid option
    And nemo-9b is left out because the profile declares no such option

  Scenario: B144.1 An agent without a located failure gets the fixed shortlist without the planner
    Given a chain of memory loops where every visit passes
    When it runs 1 memory loop on the synthetic world
    Then the loop's shortlist is the fixed one, saying the planner does not run without a located failure

  Scenario: B144.4 An agent's first loop screens only its shortlist from the profile's catalogue and settles its model
    Given a chain of memory loops where a context change for Jun helps a lot and the planner shortlists e4b-low and qwen2b-low
    When it runs 1 memory loop on the synthetic world
    Then Jun's models step screened e4b-low and qwen2b-low only, each named with the planner's reason
    And the shortlist's catalogue is the profile's options but its own route and the left-out Gemma 4 E2B
    And the memory after the loop says Jun's model is settled in learning loop 1

  Scenario: B144.4 A shortlist that names no option settles the model kept
    Given a chain of memory loops where a context change for Jun helps a lot and the planner shortlists no option
    When it runs 1 memory loop on the synthetic world
    Then Jun's models step asked nothing and recorded the model kept, the shortlist naming no option
    And the memory after the loop says Jun's model was settled with none shortlisted

  Scenario: B144.3 A later loop of an agent whose model is settled records it settled and asks nothing
    Given a chain of memory loops where a context change for Jun helps a lot
    And an earlier loop that settled Jun's model on Gemma 4 E4B in learning loop 1
    When the next memory loop runs on the synthetic world
    Then Jun's models step records "settled in learning loop 1: Gemma 4 E4B, low reasoning", asks nothing and takes no time
    And the loop's steps are models, context, harness and environment, in that order
    And the planner's dossier says Jun's model was settled in learning loop 1

  Scenario: B144.15 With the plugin route closed a harness step writes settings only and says so
    Given a chain of memory loops where a context change for Jun helps a lot
    And an earlier loop that settled Jun's model on Gemma 4 E4B in learning loop 1, after 2 refused plugins
    When the next memory loop runs on the synthetic world
    Then the harness step was asked for settings only, its label reading "new harness settings (the plugin route closed after 2 refusals)"

  Scenario: B144.17 (amended 27 Oct) Loops that adopted nothing never stop the chain
    Given a chain of memory loops where nothing any agent tries helps
    When it runs 4 memory loops on the synthetic world
    Then loops 1 to 4 each took another agent and adopted nothing, and no loop recorded a stop
    And every loop's end appends the experiment memory

  Scenario: B144.17 No open agent stops the chain and says so, and the seed jobs after it end at once
    Given a chain of memory loops where every visit passes
    And an earlier loop that settled every agent's model
    When the next 3 memory loops run on the synthetic world
    Then loop 2 records that the chain stops because no agent is open
    And no learning step ran in loop 2
    And loops 3 and 4 end at once, saying the chain stopped before learning loop 2

  Scenario: B144.18 A loop starts only when the guard and the final checkpoint end by the deadline
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 1 memory loop with 100 minutes before the deadline
    Then the loop records that the chain stops for the deadline, with 100 minutes left
    And its plan records the deadline
    When it runs 1 memory loop with 200 minutes before the deadline
    Then loop 1 takes Jun

  Scenario: B144.19 After the stop the configuration in effect plays the evaluation layout once
    Given a chain of memory loops where every visit passes
    And an earlier loop that settled every agent's model
    When the next 3 memory loops run on the synthetic world
    Then loop 2 plays the evaluation layout once and no other loop plays it

  Scenario: B144.19 Without a stop the last seed's run plays the final checkpoint
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 1 memory loop on the synthetic world
    Then loop 1 plays the evaluation layout once, after its loop ended

  Scenario: B144.30 Every learning loop has the context, harness and environment steps after its models step, and no environment pass follows the stop
    Given a chain of memory loops where nothing any agent tries helps
    When it runs 2 memory loops on the synthetic world
    Then each loop's steps are models, context, harness and environment, in that order, all for its agent
    And loop 2 plays no step after its loop ended, only the final checkpoint

  Scenario: B144.23 A lab runner that cannot answer ends the step after one retry, and the loop goes on
    Given a chain of memory loops where a context change for Jun helps a lot
    And a lab runner that answers the context and harness steps' learners 502 twice each
    When it runs 1 memory loop on the synthetic world
    Then the context step records "nothing proposed: the lab runner could not answer" with its reason, after waiting 180 seconds
    And the harness step still ran, waiting 180 seconds too, and the loop counts as one that adopted nothing
    And neither step asked its learners again after the lab runner could not answer (B144.31)

  Scenario: B156.15 Any other learner failure is recorded as failed and the loop goes on, waiting for no one
    Given a chain of memory loops where a context change for Jun helps a lot
    And a learner that fails the context step with a defect
    When it runs 1 memory loop on the synthetic world
    Then the context step was recorded as failed with the defect, and the loop went on to its harness and environment steps
    And nothing waited for a person

  Scenario: B144.2 A submission whose deadline leaves no room is refused, naming it, and nothing is queued
    Given the memory experiment's workspace on a stack
    When it is submitted with a deadline 30 minutes from now
    Then it is refused naming the deadline, and nothing is queued
    And a loop's job with a deadline runs its seed with that deadline

  Scenario: B144.11 An agent whose failure points the experiment found not measurable is not taken
    Given a chain of memory loops where a context change for Jun helps a lot
    And an earlier loop that found Jun's failure point not measurable at one decision
    When the next memory loop runs on the synthetic world
    Then the loop does not take Jun, ranking it set aside as not measurable at its failures

  Scenario: B144.16 An agent the screen could ask no canary for is not taken (B144.12)
    Given a chain of memory loops where a context change for Jun helps a lot
    And Jun has no decision it got right to guard in any run of the experiment
    When the next memory loop runs on the synthetic world
    Then the loop does not take Jun, ranking it set aside with no decision it got right to guard

  Scenario: B144.30 A store found barren earlier is searched again, and a search that finds nothing is still remembered (decision 51)
    Given a chain of memory loops where nothing any agent tries helps
    And an earlier loop after which every store was remembered as barren
    And an environment designer that finds no variant in the band
    When the next memory loop runs on the synthetic world
    Then the loop's environment step searched its agent's store
    And the memory after it records that store as barren

  Scenario: B144.31 A writing step whose learners propose nothing asks them again, three times in all, then records every refusal
    Given a chain of memory loops where a context change for Jun helps a lot
    And learners that propose no change at the context step 3 times
    When it runs 1 memory loop on the synthetic world
    Then the context step asked its learners 3 times, recorded as attempts 1, 2 and 3 that proposed nothing
    And the context step records nothing proposed, its reasons naming each of the 3 refusals
    And the learners' later asks read why the earlier ones proposed nothing

  Scenario: B144.31 A step run again after a crash resumes at the ask after those it recorded
    Given a chain of memory loops where a context change for Jun helps a lot
    And learners that propose no change at the context step 2 times, then crash
    When it runs 1 memory loop on the synthetic world, crashing once, and the loop runs again
    Then the context step's asks were 1, 2, 3 and then 3 again, each refusal recorded once, and its change screened

  Scenario: B144.31 A change proposed at the second ask is screened, and the step asks no more
    Given a chain of memory loops where a context change for Jun helps a lot
    And learners that propose no change at the context step 1 time
    When it runs 1 memory loop on the synthetic world
    Then the context step asked its learners 2 times and screened the second ask's change, adopting it

  Scenario: B144.31 After a refused plugin the harness step's next ask is settings only
    Given a chain of memory loops where a context change for Jun helps a lot
    And a coding agent that submits no plugin at the harness step's first ask
    When it runs 1 memory loop on the synthetic world
    Then the harness step's first ask allowed a plugin and its second asked for settings only

  Scenario: B144.32 An environment search without a variant in its band proposes its usable variant nearest the band, and the screen decides
    Given a chain of memory loops where a context change for Jun helps a lot
    And an environment search for Jun that keeps no variant in its band
    When it runs 1 memory loop on the synthetic world
    Then the environment step asked its search for the nearest variant outside the band
    And it screened a change labelled "a reshaped curriculum and its instructions, outside the band of learnability", its kept lines saying so

  Scenario: B144.32 An environment search without a usable variant proposes nothing
    Given a chain of memory loops where a context change for Jun helps a lot
    And an environment search for Jun that finds no usable variant
    When it runs 1 memory loop on the synthetic world
    Then the environment step records nothing proposed after 3 asks, each saying the search found no usable variant
    And the memory after the loop records the Shop as barren

  Scenario: B144.32 The stack's environment search says when the variant it kept lies outside the band
    Then a kept variant outside the band reads "outside the band of learnability" in the learners' lines, one inside it does not
    And a search asked for the nearest that kept nothing says it found no usable variant, one not asked says none was in the band

  Scenario: B144.33 An agent without a located failure has its context, harness and environment steps written for its decisions that went right and its time, screened at its canaries
    Given a chain of memory loops where every visit passes
    When it runs 1 memory loop on the synthetic world
    Then the loop's agent has no located failure and no step of it says "nothing to write for"
    And its context, harness and environment steps each asked its learners to keep its decisions that went right and make it faster
    And each of those steps screened a change at the agent's canaries only
    And the loop's plan and dossier say its changes keep its decisions that went right and make it faster

  Scenario: B144.38 Each writing step's ask names the screen's failure points and canaries in words
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 1 memory loop on the synthetic world
    Then each writing step's ask names Jun's failure point and canaries with their visits, the failure point first

  Scenario: B144.37 The planner's dossier holds each failed visit's turns before its located decision
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 1 memory loop on the synthetic world
    Then the loop's dossier holds Jun's failed visit's turns before its located decision, after its located sentence

  Scenario: B154.1 The first loop plays the evaluation layout once with the baseline condition's configuration before its ranking
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 2 memory loops on the synthetic world
    Then loop 1 recorded the starting checkpoint on the evaluation layout with its start's configuration, before ranking the agents
    And loop 2 played no starting checkpoint

  Scenario: B154.17 A spec without a checkpoint plays no starting checkpoint
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec whose checkpoint is off
    When it runs 1 memory loop on the synthetic world
    Then loop 1 played no starting checkpoint

  Scenario: B154.6 The chain stops for nothing measurable and says so
    Given a chain of memory loops where every visit passes but Dev's, which no arm answers right
    And an earlier loop that settled every agent's model and found Dev's failure not measurable
    When the next memory loop runs on the synthetic world
    Then loop 2 records that the chain stops because nothing is measurable
    And no learning step ran in loop 2

  Scenario: B154.10 A candidate refused in an earlier loop is named to the learners and not screened again
    Given a chain of memory loops where a context change for Jun helps a lot
    And an earlier loop that settled Jun's model and refused a playbook for Jun at its screen
    And Jun's learners propose that playbook again first
    When the next memory loop runs on the synthetic world
    Then the context step's asks named the refused playbook to the learners as refused in learning loop 1
    And the playbook was not screened again: its ask is recorded as identical to the refused one, and the learners were asked again

  Scenario: B154.21 A candidate refused at another layer does not stop the same piece being screened
    Given a chain of memory loops where a context change for Jun helps a lot
    And an earlier loop that settled Jun's model and refused that piece for Jun at its harness step
    And Jun's learners propose that playbook again first
    When the next memory loop runs on the synthetic world
    Then the playbook was screened in the context step

  Scenario: B154.7 With sequential screens a change that helps a lot is adopted in rounds of five, before the cap
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec whose screens are sequential
    When it runs 1 memory loop on the synthetic world
    Then Jun's context step was adopted on a sequential screen of a multiple of five asks a point, fewer than twenty
    And every screen of the loop says it was sequential

  Scenario: B154.3 With three plays, the baseline condition and each run after an adoption are played three times; decisions read the first
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays
    When it runs 2 memory loops on the synthetic world
    Then loop 1 recorded two more plays of its start and two more of its run after the adoption, each of every journey
    And loop 2's start copied loop 1's plays after the adoption
    And the ranking of loop 2 read every play of its start, its failures counted on the first

  Scenario: B154.23 With one play nothing is recorded beside the run of the processes
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 1 memory loop on the synthetic world
    Then loop 1 recorded no plays

  # Design note 155: the models step never closes a loop alone; ten asks of the start before a
  # point is judged; only a writing step's judgement is remembered; both checkpoints played.

  Scenario: B155.1 A failure point no model option answers right goes on to the context step
    Given a chain of memory loops where only Dev fails, no model option and no start answers right at Dev's failures, and a context change fixes them
    When it runs 1 memory loop on the synthetic world
    Then loop 1 takes Dev and its models step marks no point not measurable
    And Dev's context step screened at Dev's failure points and was adopted

  Scenario: B155.4 A failure point the context step also finds blind is judged, and the later steps skip it
    Given a chain of memory loops where only Dev fails, and no arm answers right at Dev's failures
    When it runs 1 memory loop on the synthetic world
    Then Dev's context step screened at Dev's failure points and judged them not measurable
    And Dev's harness and environment steps record "not measurable at its decisions"
    And the memory after loop 1 remembers Dev's failures as not measurable

  Scenario: B155.3 A sequential context step tops the start up to ten asks before it judges a point
    Given a chain of memory loops where only Dev fails, no arm answers right at Dev's failures, and a context change breaks Dev's canaries
    And a spec whose screens are sequential, with one variant a change
    When it runs 1 memory loop on the synthetic world
    Then Dev's context step stopped its candidates after 5 asks a point
    And the start was asked again at Dev's failure points until at least 10 asks, recorded on the step's verdicts
    And Dev's context step judged Dev's failure points not measurable

  Scenario: B155.5 A loop whose only blind points came from its models step sets no agent aside
    Given a chain of memory loops where only Dev fails, and no arm answers right at Dev's failures
    And learners that propose no change at any writing step
    When it runs 2 memory loops on the synthetic world
    Then the memory after loop 1 remembers none of Dev's failures as not measurable
    And the ranking of loop 2 does not set Dev aside as not measurable

  Scenario: B155.7 Both checkpoints are played as often as the run of the processes
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays
    When it runs 1 memory loop on the synthetic world
    Then loop 1 recorded two more plays of the starting checkpoint and two more of the final checkpoint, each of the evaluation layout

  # Design note 156: learning that shows in outcomes.

  Scenario: B156.1 A visit named out of reach is not worked on, and still counts as failed
    Given a chain of memory loops where only the cancelled trip's Bank visit fails
    And a spec that names the cancelled trip's Bank visit out of reach
    When it runs 1 memory loop on the synthetic world
    Then the ranking of loop 1 counts no failure of Fatima's
    And no screen of loop 1 asked at a point of the Bank's visit
    And loop 1's start still counts the Bank's visit as failed

  Scenario: B157.6 A positive change whose visits pass the sign test is adopted, and without reference plays the run after it is played once (B156.13)
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays and twenty visit replays
    When it runs 1 memory loop on the synthetic world
    Then Jun's context step replayed the shopping trip's Shop visit 20 times with the change and 20 times without, and was adopted
    And loop 1 recorded two more plays of its start and none of its run after the adoption

  Scenario: B157.4 Three replays a side never adopt, however much the change helps
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three visit replays
    When it runs 1 memory loop on the synthetic world
    Then Jun's context step replayed the shopping trip's Shop visit 3 times with the change and 3 times without, and was not adopted, its reasons reading "won 3, lost 0, p 0.12"

  Scenario: B157.4 A positive change whose visits do not pass more often with it is not adopted (as B156.9)
    Given a chain of memory loops where a context change for Jun helps at its decisions but not on its visits
    And a spec with three visit replays
    When it runs 1 memory loop on the synthetic world
    Then Jun's context step was positive at its screen, replayed its visits and was not adopted, its reasons giving the counts
    And loop 1 played no run of the processes after it

  Scenario: B156.8 A step whose screen is not positive replays no visit
    Given a chain of memory loops where nothing any agent tries helps
    And a spec with three visit replays
    When it runs 1 memory loop on the synthetic world
    Then loop 1 replayed no visit

  Scenario: B156.12 A positive step for an agent with no failing visit is adopted on its screen
    Given a chain of memory loops where every visit passes
    And a spec with three visit replays
    When it runs 1 memory loop on the synthetic world
    Then loop 1 replayed no visit

  Scenario: B156.14 A loop resumed after a step's visit replays reads them and plays them not again
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with twenty visit replays
    When it runs 1 memory loop on the synthetic world, stopping once right after a step's visit replays, and the loop runs again
    Then Jun's context step's visits were replayed once, and the step adopted once

  Scenario: B156.17 A loop resumed after a restart counts its minutes from its ranking
    Given a chain of memory loops where a context change for Jun helps a lot
    And a learner that crashes the run at the harness step
    When it runs 1 memory loop on the synthetic world on a clock a minute a read, crashing once, and the loop runs again
    Then loop 1's minutes run from its ranking's clock to its end, the minutes before the crash included

  Scenario: B157.18 The deadline's guard counts the longest recorded run of the processes once for the final checkpoint's plays, which are in flight at once (amends B156.18)
    Given a chain of memory loops where a context change for Jun helps a lot, each run of the processes taking 80 minutes
    And a spec with three plays
    When it runs 1 memory loop with 150 minutes before the deadline
    Then the loop records that the chain stops for the deadline, its words naming the final checkpoint's 80 minutes

  Scenario: B157.18 Each checkpoint's plays are in flight at once
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays
    And plays that each wait until three are in flight
    When it runs 1 memory loop on the synthetic world
    Then loop 1 recorded the starting checkpoint and the final checkpoint, each with two more plays

  Scenario: B156.20 A chosen variant is numbered among the variants its step wrote
    Then of 3 variants written, the second with no change, the third reads " (variant 3 of 3)"
    And of 1 variant written it reads nothing

  # Design note 156, amendment of 7 Dec 2026: a fixed configuration played side by side.

  Scenario: B156.22 A spec with more than five plays is refused unless it only plays the checkpoint
    Given a chain of memory loops where a context change for Jun helps a lot
    Then a spec with ten plays and the final checkpoint is refused, naming plays
    And a spec with ten plays that only plays the checkpoint loads, and one with eleven is refused

  Scenario: B156.23 A run that only plays the checkpoint plays its start's configuration and learns nothing
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec that only plays the checkpoint, four times
    When it runs 1 memory loop on the synthetic world
    Then loop 1 recorded the starting checkpoint and three more plays of it, each of the evaluation layout with its start's configuration
    And loop 1 ranked no agent, asked no learner and played no final checkpoint
    And loop 1 ended, saying it played the checkpoint 4 times

  Scenario: B156.24 The checkpoint's plays are in flight at once
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec that only plays the checkpoint, four times
    And plays that each wait until four are in flight
    When it runs 1 memory loop on the synthetic world
    Then loop 1 recorded the starting checkpoint and three more plays of it, each of the evaluation layout with its start's configuration

  # Design note 156, defects of 7 Dec 2026 (D7, D8).

  Scenario: D7 A loop asks its planner for one hypothesis per writing step, in the order the steps take them
    Given a chain of memory loops where a context change for Jun helps a lot
    When it runs 1 memory loop on the synthetic world
    Then loop 1 asked its planner for its context, harness and environment steps, in the order the steps read the hypotheses

  Scenario: D8 A step recorded as failed is not a layer tried, so the agent stays open for it
    Given a chain of memory loops where a context change for Jun helps a lot
    And a learner that fails the context step with a defect
    When it runs 1 memory loop on the synthetic world
    Then the memory after loop 1 holds the agent's harness and environment steps as tried, and not its failed context step

  # Design note 157: adoption with an error rate.

  Scenario: B157.8 Only the first visit of a step's failure points is replayed
    Given a chain of memory loops where Dev fails at two visits and his context change fixes both
    And a spec with twenty visit replays
    When it runs 1 memory loop on the synthetic world
    Then every step of loop 1 that replayed visits replayed one

  Scenario: B157.10 Before its first loop ranks, the start is played up to the reference plays, the missing plays at once
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays, twenty visit replays and ten reference plays
    And plays of the scenarios' layout that each wait until three are in flight
    When it runs 1 memory loop on the synthetic world
    Then before its ranking loop 1 recorded nine more plays of its start and a reference of all ten
    And loop 1's ranking read Jun's visit failed in ten plays

  Scenario: B157.11 A later loop copies its start's reference and plays none of it
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays, twenty visit replays and ten reference plays
    When it runs 2 memory loops on the synthetic world
    Then loop 2 recorded loop 1's reference, copied from loop 1's run, and no more plays of its start

  Scenario: B157.12 A named starting checkpoint is copied, not played
    Given a chain of memory loops where a context change for Jun helps a lot
    And a run that played the start's configuration on the evaluation layout four times, named "sim-noise"
    And a spec with three plays, twenty visit replays and ten reference plays, whose starting checkpoint is "sim-noise"
    When it runs 1 memory loop on the synthetic world
    Then loop 1's starting checkpoint and its three other plays are those of "sim-noise", and loop 1 played the evaluation layout only for its final checkpoint

  Scenario: B157.3 A named starting checkpoint played with another configuration is refused before the ranking
    Given a chain of memory loops where a context change for Jun helps a lot
    And a run that played another configuration on the evaluation layout, named "sim-other"
    And a spec with three plays, twenty visit replays and ten reference plays, whose starting checkpoint is "sim-other"
    When it runs 1 memory loop on the synthetic world, expecting it to fail
    Then it failed saying "sim-other" was played with another configuration than the start's, and loop 1 ranked no agent

  Scenario: B157.3 A named starting checkpoint that is no run is refused before the ranking
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays, twenty visit replays and ten reference plays, whose starting checkpoint is "sim-missing"
    When it runs 1 memory loop on the synthetic world, expecting it to fail
    Then it failed saying "sim-missing" recorded no starting checkpoint, and loop 1 ranked no agent

  # Design note 157 §4: a model change is measured like any other change.

  Scenario: B157.22 A model option that breaks a visit on the evaluation layout is not adopted
    Given a chain of memory loops where only Dev fails and Gemma 4 E4B fixes his visits but breaks his visits on the evaluation layout
    And a run that played the start's configuration on the evaluation layout four times, named "sim-noise"
    And a spec with three plays, twenty visit replays and ten reference plays, whose starting checkpoint is "sim-noise"
    When it runs 1 memory loop on the synthetic world
    Then Dev's models step played Gemma 4 E4B five times on the evaluation layout, every play at once, against the four plays of "sim-noise"
    And the option was not adopted, outcome not_confirmed, its reasons naming a broken visit with its counts and p

  Scenario: B157.22 A model option that breaks no visit on the evaluation layout is adopted
    Given a chain of memory loops where only Dev fails and Gemma 4 E4B fixes his visits everywhere
    And a run that played the start's configuration on the evaluation layout four times, named "sim-noise"
    And a spec with three plays, twenty visit replays and ten reference plays, whose starting checkpoint is "sim-noise"
    When it runs 1 memory loop on the synthetic world
    Then Dev's models step played Gemma 4 E4B five times on the evaluation layout, every play at once, against the four plays of "sim-noise"
    And the option was adopted, its reasons saying no visit broke on the evaluation layout

  Scenario: B157.23 Without a named starting checkpoint a model option is adopted as note 156 says, with no trial
    Given a chain of memory loops where only Dev fails and Gemma 4 E4B fixes his visits but breaks his visits on the evaluation layout
    And a spec with three plays, twenty visit replays and ten reference plays
    When it runs 1 memory loop on the synthetic world
    Then Dev's models step tried no option on the evaluation layout, and adopted Gemma 4 E4B

  Scenario: B157.13 The run after an adoption is played three times at once, and the next loop starts with all three
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays, twenty visit replays and ten reference plays
    And plays of the scenarios' layout that each wait until three are in flight
    When it runs 2 memory loops on the synthetic world
    Then loop 1's run after the adoption has two more plays
    And loop 2's start carries the run after and its two more plays

  Scenario: B157.14 A loop whose run after breaks no visit keeps its adoptions
    Given a chain of memory loops where a context change for Jun helps a lot
    And a spec with three plays, twenty visit replays and ten reference plays
    When it runs 1 memory loop on the synthetic world
    Then loop 1's check against the reference read every visit and found none broken
    And loop 1 kept Jun's context change

  Scenario: B157.15 A loop whose run after breaks a visit is reverted
    Given a chain of memory loops where Dev's context change fixes his cancelled trip and breaks his travel abroad, which no screen can see
    And a spec with three plays, twenty visit replays and ten reference plays
    When it runs 1 memory loop on the synthetic world
    Then loop 1's check found the travel abroad's Airline visit broken against the reference and reverted Dev's context step
    And loop 1 adopted nothing, its finding saying the visit, its counts and its p
    And the configuration loop 1 leaves in effect is its start's

  Scenario: B157.17 A loop after a reverted one starts from the reverted loop's start
    Given a chain of memory loops where Dev's context change fixes his cancelled trip and breaks his travel abroad, which no screen can see
    And a spec with three plays, twenty visit replays and ten reference plays
    When it runs 2 memory loops on the synthetic world
    Then loop 2's start is loop 1's start, with its ten plays

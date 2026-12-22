Feature: The experiment memory: open agents, the shortlist's checks, the stop and the deadline
  An experiment over the environment's processes keeps a memory per agent, folded from its
  loops' records: its model settled once, every option screened for it, what each layer tried
  at which failures, and the failure points no arm answered right. An agent is open when it
  has a measurable failure point and a layer not yet tried at its current failures (the
  context, harness and environment steps, and its model while unsettled), or no located
  failure and a model not yet settled; the chain stops when no agent is open, or before the
  deadline. Design note 144 as its §9 amends it.

  Scenario: B144.1 A shortlisted option the profile does not declare, the plan does not serve, or the agent runs is discarded
    Given a catalogue of e4b-low, e4b-none and qwen2b-low, the profile declaring e2b-low too and qwen4b-low being the agent's route
    When the planner names nemo-9b, e2b-low, qwen4b-low, e4b-low, e4b-low and qwen2b-low with a shortlist of 1
    Then e4b-low is chosen with the planner's reason
    And nemo-9b is discarded because the profile declares no such option
    And e2b-low is discarded because its server is not in the plan
    And qwen4b-low is discarded because the agent already runs it
    And qwen2b-low is discarded as beyond the shortlist of 1

  Scenario: B144.1 The fixed shortlist takes the most net wins for other agents, then the larger models
    Given a catalogue of e4b-low, e4b-none and qwen2b-low, the profile declaring e2b-low too and qwen4b-low being the agent's route
    And Dev's memory screened qwen2b-low with 6 wins and 1 loss and e4b-none with 1 win and 3 losses
    When the fixed shortlist of 2 is drawn for Fatima
    Then it is qwen2b-low, then e4b-low

  Scenario: B144.2 A deadline that leaves no room for the baseline condition and the final checkpoint is refused
    Given it is 2026-10-27T04:00:00Z
    Then a deadline of 2026-10-27T04:45:00Z is refused, naming the deadline and the 66 minutes needed
    And a deadline of 2026-10-27T05:10:00Z is accepted
    And a deadline of "tomorrow" is refused as not an ISO 8601 time

  Scenario: B144.16 An agent with a measurable failure and an untried layer is open; tried at its failures it is done
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When the memory is folded with no loop yet
    Then Jun is open with the models, context, harness and environment steps not yet tried, and it is next
    And Kai, without a located failure and with its model not settled, is open
    When Jun's loop settled its model and tried the context, harness and environment steps at its failures
    Then Jun is done: every layer tried at its failures, and Dev is next

  Scenario: B144.16 An agent whose failure points no arm answered right is not measurable
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Dev's loop settled its model and found its failure point unmeasurable
    Then Dev is not measurable at its failures and set aside in the ranking with that status
    And its unmeasurable points are remembered by their point keys

  Scenario: B144.16 An agent's layers open again when its failures change
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Jun's loop settled its model and tried the context, harness and environment steps at its failures
    And the next run of the processes fails Jun at another kind of decision
    Then Jun is open again with the context, harness and environment steps not yet tried, its model settled

  Scenario: B144.16 An agent the screen could ask no canary for is not open (B144.12)
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When the memory is folded with no loop yet and Jun has no decision it got right to guard
    Then Jun is set aside, with no decision it got right to guard, and Dev is next

  Scenario: B144.16 No open agent means none is chosen and the ranking says so
    Given a run of the processes where every visit passed
    When every agent's loop settled its model
    Then no agent is chosen and the reason says no agent is open

  Scenario: B144.17 (amended 27 Oct) Loops that adopted nothing leave the other agents open
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Jun's loop and Dev's loop each tried every layer at their failures and adopted nothing
    Then neither is open and the next open agent is chosen, without a stop for loops that adopted nothing

  Scenario: B144.18 The guard is the longest loop measured, 90 minutes before one (amended 27 Oct)
    Then the guard of a history without a loop is 90 minutes
    And the guard of adopting loops of 62 and 78 minutes and one of 120 that adopted nothing is 120 minutes
    And at 03:00 a loop with a guard of 78 fits a deadline of 04:53 but not one of 04:52

  Scenario: B144.15 Two refused plugins close the plugin route
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When a loop's harness step refused a plugin, and another's did too
    Then the memory counts 2 refused plugins and the plugin route is closed

  Scenario: B144.20 The agent's memory in words names its settled model, what each layer tried and the unmeasurable points
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Dev's loop settled its model and found its failure point unmeasurable
    Then Dev's memory in words says its model was settled in learning loop 1, the context step's try at its failure and the unmeasurable points

  Scenario: B144.4 A spec's model layer may take the profile's whole catalogue, leaving options out
    Then a model layer with catalogue profile, shortlist 2 and leave_out e2b-none and e2b-low resolves to every other option the profile declares but its own route
    And a model layer with a shortlist but no catalogue is refused
    And a scenarios spec with checkpoint final plays no checkpoint every fourth loop

  Scenario: B154.19 A failure an arm answered right at is measurable again
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Dev's loop settled its model and found its failure point unmeasurable
    And a later loop's screen answered right at Dev's failure in a new run of the processes
    Then Dev is open again

  Scenario: B154.5 An agent whose failures were not measurable stays set aside when a new run gives them new episodes
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Dev's loop settled its model and found its failure point unmeasurable
    And the next run of the processes fails Dev at the same decision in a new visit
    Then Dev is not measurable at its failures and set aside in the ranking with that status
    And its unmeasurable failures are remembered by their failure keys

  Scenario: B154.6 With no agent open and one not measurable, the ranking says nothing is measurable
    Given a run of the processes where only Dev failed
    When every other agent's loop settled its model, and Dev's loop found its failure point unmeasurable
    Then no agent is chosen and the reason says nothing is measurable

  Scenario: B155.5 A failure only the models step found no arm right at is neither measured nor remembered
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Dev's models step found no arm right at its failure point and no writing step screened there
    Then Dev's failure is neither measured nor remembered as not measurable

  Scenario: B155.6 A failure the models step found blind and a writing step answered right at is measurable
    Given a run of the processes where Jun failed twice and Dev once, and the others passed
    When Dev's models step found no arm right at its failure point and its context step found the start right there once
    Then Dev's failure is measured and not remembered as not measurable

  Scenario: B155.7 The deadline's guard counts the final checkpoint's plays
    Then at 03:00 a loop with a guard of 78 and a final checkpoint played 3 times fits a deadline of 06:03 but not one of 06:02
    And the deadline's words name the final checkpoint's 105 minutes

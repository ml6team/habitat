Feature: The calibration ladder over the services
  A rung of the calibration ladder is a profile of the workspace: playing it runs the
  department's validation tasks at the ladder's seeds with the agent on that profile, in a
  quarantined run. The ladder's record is those runs, and a comparison that names a ladder
  registers only on the rung it picked. The services are fakes; no model is called. Design
  note 145 §1.

  Scenario: B145.3 A profile that is no rung of the ladder is refused before anything is played
    Given a ladder over the rungs "stub" and "test" on the fakes
    When the rung is played on the "local" profile
    Then it is refused naming the rungs "stub, test"
    And no episode was played

  Scenario: B145.3 A rung plays every validation task at every seed, and its record gives write-required tasks apart
    Given a ladder over the rungs "stub" and "test" on the fakes
    And an agent that resolves task "7" alone, the only task whose gold makes a write
    When the rung is played on the "stub" profile
    Then the rung's run holds 4 graded episodes of the validation split, one per task and seed
    And the ladder's report gives "stub" as "2 of 4 (50.0%) overall; write-required tasks 2 of 2 (100.0%), other tasks 0 of 2 (0.0%)"
    And the report's first line is "# Rung picked: stub"

  Scenario: B145.3 A rung started again plays nothing it already graded
    Given a ladder over the rungs "stub" and "test" on the fakes
    And an agent that resolves task "7" alone, the only task whose gold makes a write
    When the rung is played on the "stub" profile
    And the rung is played on the "stub" profile
    Then 4 episodes were played in all

  Scenario: B145.3 The proof run is not registered when its ladder's record names no rung
    Given a ladder over the rungs "stub" and "test" on the fakes
    And a comparison spec on the "stub" profile that names the ladder
    When the comparison's plan is asked for
    Then the plan is refused at "ladder" naming "names no rung"
    And the refusal says how a rung is played
    And no comparison was registered

  Scenario: B145.3 When no rung lands in the band, the refusal says which came nearest
    Given a ladder over the rungs "stub" and "test" on the fakes
    And an agent that resolves nothing
    And the rung is played on the "stub" profile
    And the rung is played on the "test" profile
    And a comparison spec on the "stub" profile that names the ladder
    When the comparison's plan is asked for
    Then the plan is refused at "ladder" naming "stub came nearest"
    And no comparison was registered

  Scenario: B145.3 The proof run registers only on the rung its ladder picked
    Given a ladder over the rungs "stub" and "test" on the fakes
    And an agent that resolves task "7" alone, the only task whose gold makes a write
    And the rung is played on the "stub" profile
    And a comparison spec on the "test" profile that names the ladder
    When the comparison's plan is asked for
    Then the plan is refused at "profile" naming "picked the rung 'stub'"

  Scenario: B145.3 On the rung its ladder picked, the plan goes on to the registration
    Given a ladder over the rungs "stub" and "test" on the fakes
    And an agent that resolves task "7" alone, the only task whose gold makes a write
    And the rung is played on the "stub" profile
    And a comparison spec on the "stub" profile that names the ladder
    When the comparison's plan is asked for
    Then the plan is not refused, and says nothing was played or recorded

  Scenario: B145.3 The command plays a rung, plans it and prints the ladder's report
    Given a ladder over the rungs "stub" and "test" on the fakes
    When the ladder's report is asked for on the command line
    Then it prints "# No rung picked" and each rung as not played

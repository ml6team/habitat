Feature: A scenarios loop's card carries its scorecard by unit over its visits
  Every finished loop over the scenarios has a scorecard by unit: its start beside the run of
  the processes after its adoption, or its start alone, and the checkpoint's; only the visits'
  episodes count, the start's read from the run it was copied from. Design note 144 §7a, on
  the synthetic world.

  Scenario: B144.25 A finished loop's card scores its start and its run after the adoption over their visits only
    Given a chain of loops over the scenarios where a context change for Jun helps a lot
    When it runs 1 loop on the synthetic world
    And the data volume's cards are read
    Then loop 1's card carries its start and its run after the adoption, each with its stores' visits
    And the start's visits are read from the run it was copied from

  Scenario: B144.24 A running loop's card says what it plays now and carries no scorecard from other runs
    Given a chain of loops over the scenarios where a context change for Jun helps a lot
    When it runs 1 loop on the synthetic world
    And loop 1's log is cut at its first step
    Then loop 1's card is running and names what it plays now

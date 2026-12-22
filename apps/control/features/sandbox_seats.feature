Feature: Sandbox seats
  A version 2 plugin's session holds one of the sandbox pool's workers for its whole episode
  (note 108 §5), and the pool has four. An episode that needs one waits for one in control,
  before its env session opens; the replays of a change whose agent runs a plugin play the
  two configurations in turn, at the same load. Design note 157, D15, found in `-6`.

  Scenario: D15 Episodes that need a sandbox worker wait for one before they start
    Given a pool of four sandbox workers
    When six episodes whose agent runs a version 2 plugin start at once
    Then at most four hold a worker at a time, and all six finish

  Scenario: D15 An episode with no version 2 plugin takes no worker
    Given a pool of four sandbox workers, all held
    When an episode whose agent runs a version 1 plugin starts, and one with no plugin
    Then both finish without waiting

  Scenario: D15 A change whose agent runs a plugin is replayed with and without in turn
    When the replays of a change whose agent runs a plugin are ordered, 20 a side
    Then they alternate with and without the change, and at most eight are in flight

  Scenario: D15 A change whose agent runs no plugin is replayed all at once
    When the replays of a change whose agent runs no plugin are ordered, 20 a side
    Then all forty are in flight at once

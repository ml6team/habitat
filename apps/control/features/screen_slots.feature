Feature: A screen's plugin asks wait for a sandbox, not for a 503
  A screen asks the sandbox pool for its size once; an ask whose agent carries a plugin takes
  one of that many slots before it is sent, so the pool is never asked for more sandboxes than
  it has; asks without a plugin keep the screen's own concurrency. Design note 154 §7, offline.

  Scenario: B154.14 A pool that cannot be asked for its size leaves the screen's concurrency as it was, said once
    Given a screen of 24 asks in flight whose arms carry a plugin
    And a sandbox pool that cannot be asked for its size
    When the screen's 60 asks run
    Then up to 24 plugin asks were in flight at once
    And the screen said once that plugin asks may wait on 503

  Scenario: B154.11 A pool of four sandboxes has at most four plugin asks in flight
    Given a screen of 24 asks in flight whose arms carry a plugin
    And a sandbox pool of 4 workers
    When the screen's 60 asks run
    Then at most 4 plugin asks were in flight at once, and every ask was answered

  Scenario: B154.11 Asks without a plugin keep the screen's own concurrency beside the plugin asks
    Given a screen of 24 asks in flight whose start carries no plugin and whose variant carries one
    And a sandbox pool of 4 workers
    When the screen's 60 asks run
    Then at most 4 plugin asks were in flight at once
    And more than 4 asks without a plugin were in flight at once

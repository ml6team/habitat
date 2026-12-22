Feature: The sandbox hosts EnvHarness rules on a copy of the state
  The worker gives rules source EnvHarness's names, calls one hook on a copy of the state, and
  returns the decision and the copy as the hook left it. Design note 026.

  Scenario: B026.15 Code written for EnvHarness's Rules runs and reports its hooks
    Given rules source that subclasses Rules with filter_action and filter_observation, without importing them
    When the worker loads it
    Then it reports the hooks "filter_action" and "filter_observation"
    When the worker calls filter_action on a cancel
    Then the decision is blocked with the rule's reason

  Scenario: B026.15 A hook's writes come back in the returned copy, not anywhere else
    Given rules source whose filter_action deletes the first order in the state it sees
    When the worker calls filter_action with a state of two orders
    Then the returned copy has one order
    And the decision is to pass

  Scenario: B026.13 A rule that draws from random decides the same for the same draw seed
    Given rules source that blocks when random draws below 0.5
    When the worker calls filter_action twice with the same draw seed
    Then both decisions are equal

  Scenario: Source that does not define _Rules is reported, not run
    Given rules source that defines no _Rules class
    When the worker loads it
    Then it reports a load error

  @docker
  Scenario: B026.15 The rules host runs under gVisor with no network
    Given rules source whose filter_action tries to open a network connection
    When the worker calls filter_action under runsc
    Then the decision is to pass with the hook's error reported

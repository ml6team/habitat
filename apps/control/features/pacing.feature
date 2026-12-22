Feature: An episode claims the slots of the servers its own routes reach, per arm
  An episode holds slots on the backends its agent's modules and its customer call, with the
  arm's option, per-module options and simulator member resolved; a paced local server carries
  each arm's slots, so k arms on it get k times its slots; a hosted or unpaced backend keeps
  one limit for the run. Episodes start when every slot of their claim is free, so a full arm
  never holds back another. Design note 124, amendment §8.

  Background:
    Given the reference workspace with a "paced" profile: the agent on "srv_a", the customer on "srv_c", options "opt-b" on "srv_b" and "opt-a" on "srv_a", simulator "m-d" on "srv_d", every server paced at 2 slots

  Scenario: B124.21 An option arm's episode never holds a slot on the profile's agent server
    When the claim of an episode of "ava" on option "opt-b" is resolved
    Then it holds "srv_b" and "srv_c" and not "srv_a"

  Scenario: B124.21 A simulator member's episode never holds a slot on the profile's customer server
    When the claim of an episode of "ava" with simulator "m-d" is resolved
    Then it holds "srv_a" and "srv_d" and not "srv_c"

  Scenario: B124.21 A module on its own option holds that option's server beside the profile's
    When the claim of an episode of "ava" with module "resolve" on option "opt-b" is resolved
    Then it holds "srv_a", "srv_b" and "srv_c"

  Scenario: B124.22 A server two arms call carries both arms' slots, each arm's own server its own
    When 12 episodes play, 6 on option "opt-b" and 6 on the profile's routes
    Then 2 were in flight at once on "srv_a" and 2 on "srv_b"
    And 4 were in flight at once on "srv_c"

  Scenario: B124.22 Two arms on one server get twice its slots, at most its slots each
    When 12 episodes play, 6 on option "opt-a" and 6 on the profile's routes
    Then 4 were in flight at once on "srv_a"
    And no arm had more than 2 in flight at once

  Scenario: B124.22 Arms that differ only in context or harness are one arm
    When 12 episodes play on the profile's routes as two layer arms
    Then 2 were in flight at once on "srv_a"

  Scenario: B124.22 A hosted backend keeps one limit for the run
    Given the customer on a hosted backend paced at 2 slots
    When 12 episodes play, 6 on option "opt-b" and 6 on the profile's routes
    Then 2 were in flight at once on the hosted backend

  Scenario: B124.22 An unpaced local server runs one episode at a time, whatever the arms
    Given "srv_c" without pacing
    When 12 episodes play, 6 on option "opt-b" and 6 on the profile's routes
    Then 1 was in flight at once on "srv_c"

  Scenario: B124.25 A full arm does not hold back another arm's episodes
    When 6 episodes on the profile's routes, listed first, wait for an episode on option "opt-b" to finish
    Then every episode finished

  Scenario: B124.21 The bake-off plays its option arms at once, each on its own server
    Given the dev check's options "qwen2b-none" and "e4b-low" on servers of their own and the customer on a third, each paced at 9 slots
    When the dev check runs with both options
    Then 18 episodes were in flight at once

  Scenario: B143.38 A baseline's journeys hold their visits' agents' servers, so they play at once
    When a journey of the workspace's first two agents is claimed
    Then it holds "srv_a" and "srv_c", and 2 such journeys may be in flight at once

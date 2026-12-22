Feature: Playing a journey visit by visit (design note 127)
  A journey is a customer's agent visiting companies in turn. Control plays each visit as an
  ordinary episode at its company with that company's agent, gives each visit the handover
  notes of the visits before, and records the journey around its episodes: it passes when
  every visit passes.

  Background:
    Given the reference workspace with fake services that serve a shop-then-airline journey

  Scenario: B127.1 A journey with a visit to a company without an agent plays nothing
    When the journey is played with an agent for the shop only
    Then it is refused naming the airline
    And no episode and no journey is recorded

  Scenario: B127.1 A visit whose episode fails fails the journey's play, and nothing passes
    Given the airline's rollout fails for every episode
    When the journey is played with the environment's agents
    Then the play fails and no JourneyCompleted is recorded

  Scenario: B127.2 Each visit is an episode at its company, in order, with the notes so far
    When the journey is played with the environment's agents
    Then the shop's visit ran first with gus and the airline's second with dev
    And the shop's visit opened with no notes and the airline's with the shop's note
    And every visit's EpisodeStarted carries the journey's id

  Scenario: B127.4 The journey passes only when every visit passes
    Given the airline's visits fail their grade
    When the journey is played with the environment's agents
    Then the journey's outcome is a fail
    And JourneyStarted precedes every episode and names each visit's company, task and agent
    And JourneyCompleted follows the last episode with both episodes, their outcomes and notes

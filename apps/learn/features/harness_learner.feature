Feature: The harness learner searches a profile's settings within the envelope
  GEPA's optimize_anything proposes an agent's harness settings as one JSON text. A
  candidate that is not valid settings, or breaks the envelope, scores 0 and runs no
  episode; reflection reads train episodes only; the real engine finds the lever the
  evidence points at. Design note 042.

  Scenario: B042.1 A candidate that is not JSON scores 0 and submits no job
    Given the seed profile of "ava" and the default envelope
    And a job API that fails every episode
    When the candidate text "max_steps: 20" is evaluated on train task "1"
    Then it scores 0
    And its side information names "not JSON"
    And no job was submitted

  Scenario: B042.1 A candidate with an unknown setting scores 0 and submits no job
    Given the seed profile of "ava" and the default envelope
    And a job API that fails every episode
    When the candidate text '{"max_tokens": 10}' is evaluated on train task "1"
    Then it scores 0
    And its side information names "max_tokens"
    And no job was submitted

  Scenario: B042.1 A candidate outside the envelope scores 0 and submits no job
    Given the seed profile of "ava" and the default envelope
    And a job API that fails every episode
    When a candidate that sets the step limit to 35 is evaluated on train task "1"
    Then it scores 0
    And its side information names "cap of 30"
    And no job was submitted

  Scenario: B042.1 A reflection answer that is not JSON never reaches the job API
    Given the seed profile of "ava" and the default envelope
    And a job API that passes an episode only with "argument_repair" on
    And a reflection model that answers "I would turn on argument repair."
    When a harness round runs with a budget of 10 on 4 train and 2 validation tasks
    Then the round returns the seed only
    And every profile the job API saw was the seed's

  Scenario: B042.2 Side information holds train episodes only
    Given the seed profile of "ava" and the default envelope
    And a job API that fails every episode
    When the seed is evaluated on train task "1" and validation task "7"
    Then the train task's side information holds the opening, the actions, the feedback, the tokens and the interventions
    And the validation task's side information holds no opening, actions or feedback

  Scenario: B042.6 The real engine turns on argument_repair when the evidence points at it
    Given the seed profile of "ava" and the default envelope
    And a job API that passes an episode only with "argument_repair" on
    And a reflection model that proposes the seed with "argument_repair" added
    When a harness round runs with a budget of 14 on 4 train and 2 validation tasks
    Then the best candidate has "argument_repair" on
    And its parent is the seed, candidate 0
    And the round counted every episode the job API ran
    And every profile the job API saw was the seed's or the best candidate's

  Scenario: B042.7 The reflection background holds the schema, the catalogue and the step cap
    Given the seed profile of "ava" and the default envelope
    When the reflection background is built
    Then it holds the settings' JSON Schema
    And it names every middleware and sub-agent with its description
    And it states the step cap of 30

Feature: Episodes run the agent's active context, and people can roll it back
  Control resolves each agent's active context from the run's registry, registers the
  harness's defaults as the seed the first time, sends the context to the rollout, and
  records which one ran. Design note 020.

  Scenario: B020.5 A context written for another agent is refused before anything is recorded
    Given a run in which "ava" has run one episode
    When a context owned by "ben" is proposed for "ava"
    Then it is refused naming the agent
    And the run's log is unchanged

  Scenario: B020.7 An artefact edited on disk is refused
    Given a stored context artefact
    When its file is edited on disk
    Then reading it is refused

  Scenario: B020.9 The first episode registers and promotes the seed once
    Given a new run
    When agent "ava" runs retail task "1"
    And agent "ava" runs retail task "2"
    Then the seed context is registered and promoted once, by the system
    And both episodes record the seed's id

  Scenario: B020.10 A promoted context is what the rollout runs
    Given a run in which a candidate context for "ava" was promoted by a person
    When agent "ava" runs retail task "1"
    Then the rollout received the candidate's instructions and lessons
    And the episode records the candidate's id

  Scenario: B020.11 A person rolls an agent back
    Given a run in which a candidate context for "ava" was promoted by a person
    When the operator rolls "ava" back
    Then the seed context of "ava" is active again
    And the log records the rollback by a person

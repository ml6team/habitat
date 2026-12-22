Feature: evalsync pushes rubrics to Langfuse and brings scores back for control to record
  Each rubric becomes a Langfuse evaluator with Habitat's own judge prompt, over one
  observation per episode that evalsync sends; scores come back joined to their episode
  and rubric, or the episode is unscored with the reason. Sealed episodes never leave the
  grader. Design note 080.

  Scenario: B080.1 A request holding a sealed episode is refused and nothing is sent
    Given a Langfuse that answers every call
    And a judge request for train episode "e1" and sealed episode "e2"
    When evalsync judges the request
    Then it is refused naming the sealed episode
    And no call reached Langfuse

  Scenario: B080.2 A score that is not a number in [0, 1] fails closed
    Given a Langfuse whose completion score for episode "e1" is 3 and whose quality score is 0.5
    And a judge request for train episode "e1"
    When evalsync pulls the scores
    Then episode "e1" is unscored on completion with a reason mentioning "outside [0, 1]"
    And episode "e1" has quality 0.5

  Scenario: B080.3 Scores that do not arrive in time leave the episode unscored
    Given a Langfuse that never scores
    And a judge request for train episode "e1" with a wait of 0 seconds
    When evalsync judges the request
    Then episode "e1" is unscored on both rubrics with a reason mentioning "not scored within 0 s"

  Scenario: B080.5 Pushing creates the connection, one evaluator and one rule per rubric
    Given a Langfuse with no evaluators
    When evalsync pushes the completion and quality rubrics
    Then there is one LLM connection per judge role, each pointing at the gateway with its role as its only model
    And there is one evaluator per rubric named with its digest, whose prompt is Habitat's judge prompt
    And there is one rule per rubric that matches only observations named "habitat.episode" of kind "episode"

  Scenario: B080.5 Pushing again creates nothing new
    Given a Langfuse that already holds the evaluators and rules of the current rubrics
    When evalsync pushes the completion and quality rubrics
    Then no evaluator or rule was created

  Scenario: B080.6 An episode is sent as one observation with the judge's view
    Given a Langfuse that answers every call
    And a judge request for train episode "e1" with a wait of 0 seconds
    When evalsync judges the request
    Then one span was sent for "e1" with a trace id derived from the episode id
    And its input is the episode's view and its attributes name the episode, agent, department, task and split
    And nothing of the grade was sent

  Scenario: B080.7 Scores join their episode and rubric; others are ignored
    Given a Langfuse with completion scores for episodes "e1" and "e2", a score for an unknown trace and a score of another evaluator
    And a judge request for train episodes "e1" and "e2"
    When evalsync pulls the scores
    Then episode "e1" and "e2" each have their own completion score with the evaluator's comment as feedback
    And no other score was used

  @docker
  Scenario: B080.5 B080.6 Against the stack's Langfuse
    Given the stack's Langfuse is up with the project's keys
    When evalsync pushes the rubrics and sends one episode
    Then Langfuse lists the evaluators and the episode's observation

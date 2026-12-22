Feature: Sealed episodes are judged inside the grader and leave it as means
  The grader judges each sealed episode with the rubrics of its own constitution and
  answers with each arm's completion and quality means only: no score, feedback, task id
  or trace of a sealed episode leaves it. Design note 079 (B059.4, B059.13).

  Scenario: B079.5 The answer carries each arm's means and nothing per episode
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And rubrics for completion and quality in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    And scripted judges that score completion 1.0 on passed episodes and 0.0 on failed ones, and quality 0.5
    When the grader runs the sealed evidence with the judges
    Then the candidate's completion is 1.0 and the incumbent's is 0.0
    And both arms' quality is 0.5
    And no sealed task id, digest, transcript or judge feedback appears in the answer

  Scenario: B079.5 Unscored sealed episodes leave the means unset
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And rubrics for completion and quality in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    And scripted judges that answer every rubric with "unsure"
    When the grader runs the sealed evidence with the judges
    Then neither arm has a completion or a quality

  Scenario: B079.5 Without judges in the request nothing is judged
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And rubrics for completion and quality in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    When the grader runs the sealed evidence
    Then neither arm has a completion or a quality

  Scenario: B079.6 The grader judges only with its own rubrics
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a completion rubric only in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    And scripted judges that score completion 1.0 on passed episodes and 0.0 on failed ones, and quality 0.5
    When the grader runs the sealed evidence with the judges
    Then the candidate's completion is 1.0 and the incumbent's is 0.0
    And neither arm has a quality

  Scenario: B079.5 A judge endpoint is called through the grader's own model route
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And rubrics for completion and quality in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    And judge endpoints whose model answers '{"score": 0.8, "feedback": "ok"}'
    When the grader runs the sealed evidence with the judges
    Then both arms' completion is 0.8
    And every judge call named the rubric's judge role and carried the episode's view, not its grade

  # Design note 097: the grader calls only its rubrics' judge roles, each call marked sealed.

  Scenario: B097.4 A judge endpoint for another role than the rubric's judge is not called
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And rubrics for completion and quality in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    And judge endpoints for "agent.ava.resolve" on completion and "judge.completion" on quality, whose model answers '{"score": 0.8, "feedback": "ok"}'
    When the grader runs the sealed evidence with the judges
    Then no judge call was made
    And neither arm has a completion or a quality

  Scenario: B097.5 Every sealed judge call carries the sealed mark
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And rubrics for completion and quality in the grader's constitution
    And a candidate that passes every sealed task and an incumbent that passes none
    And judge endpoints whose model answers '{"score": 0.8, "feedback": "ok"}'
    When the grader runs the sealed evidence with the judges
    Then every judge call carried the sealed header

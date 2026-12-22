Feature: Judges score every train and validation episode control runs
  Rubrics are constitution files `habitat validate` checks. With a judge host set, every
  train and validation episode is judged once it is graded, and each score is recorded by
  the system with the rubric's digest; without one, nothing is judged and the result says
  so. Design notes 079 and 081.

  Scenario: B079.2 A rubric whose name is not its file's stem is refused
    Given the reference workspace with a completion rubric named "finished"
    When the judges are checked
    Then the check fails naming "completion.yaml" and "name"

  Scenario: B079.2 A rubric whose judge is not a declared judge role is refused
    Given the reference workspace with a quality rubric judged by "judge.unknown"
    When the judges are checked
    Then the check fails naming "quality.yaml" and "judge"

  Scenario: B079.2 A judges directory without the quality rubric is refused
    Given the reference workspace without a quality rubric
    When the judges are checked
    Then the check fails naming "quality"

  @checkout
  Scenario: B079.2 The reference workspaces' rubrics are valid
    When the judges of every example workspace are checked
    Then each passes with the rubrics "completion" and "quality"

  Scenario: B079.8 Without a judge host nothing is judged
    Given a run in which "ava" has the seed context active
    When agent "ava" runs train task "1" without judges
    Then no EvaluationScored is recorded
    And the episode's result says the judges are off

  Scenario: B079.7 A train episode is judged on both rubrics and the scores are recorded by the system
    Given a run in which "ava" has the seed context active
    And scripted judges that score completion 1.0 and quality 0.5 on retail
    When agent "ava" runs train task "1" with the judges
    Then the log records 2 EvaluationScored for the episode by the system, after its EpisodeGraded
    And each names its rubric's digest, its judge role and the host "scripted"
    And the completion score is 1.0 with the scripted feedback

  Scenario: B079.7 An unparseable answer records nothing and keeps the reason with the result
    Given a run in which "ava" has the seed context active
    And scripted judges that score completion 1.0 and answer quality with "no idea"
    When agent "ava" runs train task "1" with the judges
    Then the log records 1 EvaluationScored for the episode by the system, after its EpisodeGraded
    And the episode's quality judge is unscored with a reason mentioning "no JSON object"

  Scenario: B079.7 Every job of a learning round is judged
    Given a run in which "ava" has the seed context active
    And scripted judges that score completion 1.0 and quality 0.5 on retail
    And a learner that evaluates the seed and one candidate on validation task "7" and proposes the candidate
    When a context round runs for "ava" with the judges
    Then every episode of the round has a completion and a quality EvaluationScored
    And every job result the learner received carried both judges' scores

  Scenario: B079.7 The gate's validation runs are judged and their scores reach the evidence
    Given a run in which "ava" has a proposed candidate context
    And scripted judges that score completion 1.0 and quality 0.5 on every department
    When the gate decides on the candidate with the judges and a sealed answer with judged arms
    Then every validation episode of the gate has a completion and a quality EvaluationScored
    And the decision's validation evidence has completion 1.0 and quality 0.5 for both arms
    And the sealed request carried the scripted answers and no sealed score was recorded in the log

  Scenario: B079.12 Recorded episodes are judged once
    Given a run in which "ava" ran train task "1" and validation task "7" without judges
    And scripted judges that score completion 1.0 and quality 0.5 on retail
    When the run's unscored episodes are judged
    Then both episodes have a completion and a quality EvaluationScored
    And judging the run's unscored episodes again records nothing

  Scenario: B081.7 The calibration command reports real and simulated agreement apart
    Given a run with completion and quality scores and reviews by a real and a simulated person
    When the judges' calibration is printed for the run
    Then it prints a row per rubric with real and simulated labels and agreement apart
    And it says the floor of 50 labels at 0.8 is not met

  # Note 081, amended 10 Oct 2026: the gate reads the completion judge's calibration.

  Scenario Outline: B081.8 Below the calibration floor the completion guard still skips, and says so
    Given a run in which "ava" has a proposed candidate context that passes validation
    And <labels> episodes of the run reviewed by real people, <against> of them against the completion judge
    When the gate decides on the candidate with sealed arms whose completion fell from 0.9 to 0.5
    Then the completion reason is "skip", names a drop of 0.40 and says "<found>"
    And the decision is "promote"

    Examples:
      | labels | against | found                                                                         |
      | 49     | 0       | not calibrated (49 labels, 100% agreement with people; needs 50 labels at 80% agreement) |
      | 50     | 11      | not calibrated (50 labels, 78% agreement with people; needs 50 labels at 80% agreement)  |

  Scenario: B081.9 Simulated people's reviews never count toward the floor
    Given a run in which "ava" has a proposed candidate context that passes validation
    And 50 episodes of the run reviewed by simulated people, 0 of them against the completion judge
    When the gate decides on the candidate with sealed arms whose completion fell from 0.9 to 0.5
    Then the completion reason is "skip", names a drop of 0.40 and says "not calibrated (0 labels, no agreement with people"
    And the decision is "promote"

  Scenario: B081.10 With a calibrated judge a completion drop holds for a person
    Given a run in which "ava" has a proposed candidate context that passes validation
    And 50 episodes of the run reviewed by real people, 0 of them against the completion judge
    When the gate decides on the candidate with sealed arms whose completion fell from 0.9 to 0.5
    Then the completion reason is "hold", names a drop of 0.40 and says "the judge is calibrated (50 labels, 100% agreement with people)"
    And the decision is "hold"
    And a person was asked about the decision
    And the candidate was not promoted

  Scenario: B081.10 With a calibrated judge a drop within the guard passes
    Given a run in which "ava" has a proposed candidate context that passes validation
    And 50 episodes of the run reviewed by real people, 0 of them against the completion judge
    When the gate decides on the candidate with sealed arms whose completion fell from 0.9 to 0.85
    Then the completion reason is "pass" and says "the judge is calibrated (50 labels, 100% agreement with people)"
    And the decision is "promote"

  # Design note 097: evalsync in control's image.

  Scenario: B097.11 In the image the langfuse host runs evalsync's own interpreter
    When the langfuse host's command for "judge" is built with HABITAT_EVALSYNC_PYTHON "/opt/evalsync/bin/python"
    Then the command is "/opt/evalsync/bin/python -I -m habitat_evalsync judge"

  Scenario: B097.11 Natively the langfuse host runs evalsync through uv
    When the langfuse host's command for "push" is built without HABITAT_EVALSYNC_PYTHON
    Then the command is "uv run --frozen --project <checkout>/apps/evalsync python -m habitat_evalsync push"

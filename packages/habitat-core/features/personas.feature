Feature: A persona reads what a person on its route reads and answers with a verdict, or not at all
  A persona is a workspace file: who the simulated person plays, the routes it answers, its
  model role and its prompt. It reads the request's subject (an episode's conversation, a
  decision's evidence; never a sealed episode, never gold) and answers with a verdict the
  subject allows and a note. An answer that is not such a verdict is no answer. Design
  note 084.

  Scenario Outline: B084.1 A persona file is refused naming what is wrong
    When the persona file "<file>" is loaded with <change>, against the declared roles "person.desk_reviewer"
    Then it is refused naming "<field>"

    Examples:
      | file               | change                           | field  |
      | desk_reviewer.yaml | the name "reviewer"              | name   |
      | desk_reviewer.yaml | the role "judge.completion"      | role   |
      | desk_reviewer.yaml | the role "person.approver"       | role   |
      | desk_reviewer.yaml | the routes "review_desk,plugins" | routes |
      | desk_reviewer.yaml | an empty prompt                  | prompt |

  Scenario Outline: B084.2 An answer that is not a verdict gives no answer
    When the answer <answer> to a request on <subject> is parsed
    Then there is no answer, and the reason says "<reason>"

    Examples:
      | answer                                | subject    | reason                      |
      | "Looks fine to me."                   | an episode | no JSON object              |
      | '{"note": "fine"}'                    | an episode | no verdict                  |
      | '{"verdict": 3, "note": "x"}'         | an episode | no verdict                  |
      | '{"verdict": "approve", "note": "x"}' | an episode | not a verdict on an episode |
      | '{"verdict": "ok", "note": "x"}'      | a decision | not a verdict on a decision |

  Scenario: B084.3 A trace the log names but the archive lacks gives no view
    Given a run with a handed-off episode whose grade names a trace
    And the run's archive lacks that trace
    When the person's view of the handoff's request is built
    Then there is no view, and the reason names the missing trace

  Scenario: B084.3 An episode recorded without a trace is shown from the log alone
    Given a run with a handed-off case on the floor recorded without a trace
    When the person's view of the handoff's request is built
    Then it says no conversation was recorded, and holds the agent, the task and the handoff

  Scenario: B084.4 The parser never makes a verdict up
    Given any text a model might answer with
    When it is parsed as an answer to a request on an episode, a decision or a promotion
    Then a parsed verdict is one the text contains and the subject allows

  Scenario: B084.5 An episode's view holds the conversation and the outcome, not gold
    Given a run with a handed-off episode whose archive holds its conversation
    When the person's view of the handoff's request is built
    Then it holds the request's reason, the conversation, how it ended, that it was handed off and the grader's outcome
    And it holds none of the grader's checks, gold or the state diff

  Scenario: B084.6 A decision's view holds the gate's evidence
    Given a run with a supervised recommendation and its request
    When the person's view of the decision's request is built
    Then it holds the gate's outcome and mode and every reason with its verdict and text

  Scenario: B084.7 A persona's digest names its prompt, routes and model
    Given any persona and model route
    When the digest is computed twice
    Then both are equal
    And changing the prompt, the routes or the route's model changes it

  # Amended by note 122 §3: every persona whose routes hold the request's route answers, as a
  # panel, instead of only the first by name.
  Scenario: B084.8 Each request goes to every persona whose routes hold its route
    Given personas "gate_second" and "gate_approver" answering the gate and "desk_reviewer" answering the review desk
    And a run with a handed-off episode, a supervised recommendation and a tamper alarm simulated people may answer
    When the person plans with those personas
    Then the handoff's request goes to "desk_reviewer" and the decision's to "gate_approver" and "gate_second"
    And it skips the alarm's request, saying no persona answers the alarms route

  Scenario Outline: B084.9 A verdict becomes the answer its subject takes
    When the verdict "<verdict>" with the note "<note>" answers a request on <subject>
    Then the answer is <answer>

    Examples:
      | verdict     | note          | subject     | answer                                           |
      | approve     | Within bounds | a decision  | an approval with the reason "Within bounds"      |
      | decline     | Not yet       | a decision  | a decline with the reason "Not yet"              |
      | keep        | Holds up      | a promotion | a keep with the note "Holds up"                  |
      | roll_back   | Worse         | a promotion | a rollback with the reason "Worse"               |
      | rework      | Missed it     | an episode  | a review "rework" with the note "Missed it"      |
      | grade_wrong | It passed     | a case      | a review "grade_wrong" with the note "It passed" |
      | acknowledge | Seen          | an alarm    | an acknowledgement with the note "Seen"          |

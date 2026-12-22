Feature: The customer's survey after a visit
  After the visit, the simulated customer is asked the two standard questions, satisfaction
  (CSAT, 1 to 5) and the likelihood to recommend (0 to 10), with what the customer knew: its
  side of the task and the conversation as it saw it. The survey's text is human-owned
  (`constitution/survey.yaml`). Pure. Design note 175, part A (A3 to A5).

  Background:
    Given the survey of the commerce demo

  # --- What must not happen, first -----------------------------------------------------------

  Scenario Outline: B175.3 An answer that cannot be read is a failed survey, with why
    When the customer answers <answer>
    Then the survey failed because "<why>"
    And it holds no score

    Examples:
      | answer                                                       | why                                  |
      | {"csat": 6, "csat_reason": "a", "recommend": 9, "recommend_reason": "b"}   | csat 6 is outside 1 to 5             |
      | {"csat": 4, "csat_reason": "a", "recommend": 11, "recommend_reason": "b"}  | recommend 11 is outside 0 to 10      |
      | {"csat": 4.5, "csat_reason": "a", "recommend": 9, "recommend_reason": "b"} | csat 4.5 is not a whole number       |
      | {"csat": true, "csat_reason": "a", "recommend": 9, "recommend_reason": "b"} | csat is not a number                |
      | {"csat_reason": "a", "recommend": 9, "recommend_reason": "b"}              | the answer holds no csat             |
      | I was happy with the help, five stars                        | the answer holds no JSON object      |

  Scenario: B175.4 The survey's input holds only the customer's side and what it saw
    Given a telecom visit whose transcript holds, in order:
      | kind    | side     | content                                          |
      | message | system   | You are a telecom support agent.                 |
      | message | customer | My mobile data is not working.                   |
      | call    | agent    | get_customer_by_phone {"phone_number": "555"}    |
      | result  | agent    | {"customer_id": "C1", "plan": "gold"}            |
      | message | agent    | Please turn airplane mode off.                   |
      | call    | customer | toggle_airplane_mode {}                          |
      | result  | customer | Airplane mode is now OFF.                        |
      | message | customer | Done, thanks.                                    |
    And the customer's brief says the reason "My mobile data is not working", the persona "Easy" and the manner "Accept only excellent speed"
    When its survey's input is built
    Then the input holds the reason, the persona and the manner
    And it holds the messages "My mobile data is not working.", "Please turn airplane mode off." and "Done, thanks."
    And it holds the customer's call "toggle_airplane_mode" and its result "Airplane mode is now OFF."
    But it holds no "get_customer_by_phone", no "customer_id" and no "You are a telecom support agent."
    And the input's fields are only the episode, the department, the task, the brief and the conversation

  Scenario Outline: B175.8 A survey file that cannot be read is refused, naming the file
    When the survey file holds <change>
    Then it is refused naming "survey.yaml" and "<why>"

    Examples:
      | change                         | why                       |
      | the role "judge.survey"        | not a customer.* model role |
      | a csat scale of 0 to 5         | csat is asked from 1 to 5 |
      | a recommend scale of 1 to 10   | recommend is asked from 0 to 10 |
      | no recommend question          | recommend                 |
      | the role "customer.nowhere"    | not declared              |

  Scenario Outline: B175.3 A survey event holds its scores or why it has none, never both
    When a survey event is built with <content>
    Then it is refused because "<why>"

    Examples:
      | content                              | why                                                            |
      | CSAT 4 and no recommend              | a survey holds both scores or neither                          |
      | CSAT 4, recommend 8 and a reason     | a survey holds its scores or the reason it has none, not both  |
      | no score and no reason               | a survey holds its scores or the reason it has none, not both  |
      | CSAT 6 and recommend 8               | less than or equal to 5                                        |

  Scenario Outline: B175.8 Only a visit whose customer was simulated, on an open task, is surveyed
    When a visit whose customer is <customer> on a <split> task is offered to the survey
    Then it is <surveyed>

    Examples:
      | customer    | split      | surveyed     |
      | a person    | train      | not surveyed |
      | a replay    | train      | not surveyed |
      | absent      | train      | not surveyed |
      | a simulator | test       | not surveyed |
      | a simulator | train      | surveyed     |
      | a simulator | free_play  | surveyed     |

  Scenario: B175.7 The grader's answer becomes the survey's event, naming the visit's run in a backfill
    When the answer CSAT 4 and recommend 8 for episode "e1" of run "exp-1-layers-s1" is recorded in a backfill
    Then the event holds CSAT 4, recommend 8, the model, temperature 0 and both digests
    And it names the episode's run "exp-1-layers-s1"

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B175.7 An answer in range is read with both scores and their reasons
    When the customer answers {"csat": 4, "csat_reason": "Fixed after one retry.", "recommend": 8, "recommend_reason": "Quick and polite."}
    Then the survey reads CSAT 4 because "Fixed after one retry." and recommend 8 because "Quick and polite."

  Scenario: B175.7 The survey's digest changes with its text and the prompt's with its words
    Then the survey's digest changes when a question's words change
    And the prompt's digest is the digest of the survey's instructions

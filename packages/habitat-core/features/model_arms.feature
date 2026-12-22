Feature: Experiments name models and reasoning levels, resolved against the profile's routes
  An experiment file states its profile, its baseline and the models under test with the
  reasoning levels to try on each; one pre-pass resolves every pair to exactly one route of the
  profile and records each arm with its route's digest. Design note 123 §1; plan decision 27.

  Background:
    Given a profile "local_fast" whose agent route is "qwen4b" at reasoning "none"
    And options "q2-none" on "qwen2b" at "none", "q4-low" on "qwen4b" at "low" and "e4-low" on "e4b" at "low"

  Scenario: B123.1 An options list is refused with a pointer to the new form
    Given a frontier file that lists options "q2-none" and "q4-low"
    When it is resolved for the profile "local_fast"
    Then it is refused naming "options" and "models"

  Scenario: B123.1 A pair no option serves is refused
    Given a frontier file whose baseline is "qwen4b" at "none" and whose models are "qwen9b" at "none"
    When it is resolved for the profile "local_fast"
    Then it is refused naming "qwen9b" and "none"

  Scenario: B123.1 A pair two options serve is refused
    Given another option "dup" on "qwen2b" at "none"
    And a frontier file whose baseline is "qwen4b" at "none" and whose models are "qwen2b" at "none"
    When it is resolved for the profile "local_fast"
    Then it is refused naming "qwen2b", "q2-none" and "dup"

  Scenario: B123.1 A baseline that is not the profile's route is refused
    Given a frontier file whose baseline is "qwen2b" at "none" and whose models are "e4b" at "low"
    When it is resolved for the profile "local_fast"
    Then it is refused naming "baseline" and "qwen4b"

  Scenario: B123.1 A level listed twice is refused
    Given a frontier file whose baseline is "qwen4b" at "none" and whose models are "e4b" at "low" and "low"
    When it is resolved for the profile "local_fast"
    Then it is refused naming "e4b" and "twice"

  Scenario: B123.2 A file for another profile is refused
    Given a frontier file whose baseline is "qwen4b" at "none" and whose models are "e4b" at "low"
    When it is resolved for the profile "fast"
    Then it is refused naming "local_fast" and "fast"

  Scenario: B123.5 Each pair resolves to one route, and the baseline pair is the baseline arm
    Given a frontier file whose baseline is "qwen4b" at "none" and whose models are "qwen2b" at "none", "qwen4b" at "none" and "e4b" at "low"
    When it is resolved for the profile "local_fast"
    Then the role's options are "q2-none" and "e4-low"
    And the arm table holds the baseline, "q2-none" and "e4-low", each with its model, reasoning level and a route digest
    And the baseline arm has no option

  Scenario: B123.13 Every experiment file of the reference workspaces resolves on its profile
    Given the reference workspaces' experiment files
    Then each one that names models resolves on its own profile
    And none names an option label

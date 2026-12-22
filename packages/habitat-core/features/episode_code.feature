Feature: The code on the episode path has a digest
  The env runtime and the rollout report a digest of the code they run, so a baseline scan
  and a condition's fingerprint change when that code changes. Design note 130 §7.

  Scenario: B130.10 The digest follows the files' content, not their order
    Given the source files "a.py" holding "x = 1" and "b.py" holding "y = 2"
    Then their digest is the same in either order
    And it changes when "b.py" holds "y = 3"
    And it changes when "b.py" is named "c.py"

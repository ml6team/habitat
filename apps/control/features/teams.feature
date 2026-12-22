Feature: A team episode in control
  Control opens a team session for the front desk and plays each colleague a handover seats
  with that agent's own context, models and tool key; the episode is graded once and its
  summary adds up the seats. A department played without its team runs as before. The
  services are fakes. Design note 133.

  Scenario: B133.6 A team episode plays each seat with its own agent and is graded once
    Given the reference workspace on fake services whose Gus hands over to Jun
    When a retail episode is played by the team
    Then the session was opened for the team with Gus at the front desk
    And the rollout played Gus, then Jun with Jun's seat
    And the episode was graded once and its usage holds both agents

  Scenario: B133.7 A department played without its team runs exactly as before
    Given the reference workspace on fake services whose Gus hands over to Jun
    When a retail episode is played by Gus alone
    Then the session was opened without a team
    And the rollout played Gus only

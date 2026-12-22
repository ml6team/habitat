Feature: Eligible supply in a pool, by fault count and kind
  A pool group is a τ task id without its persona. A telecom id names its faults; a fault's
  kind is read from the fix τ requires of it in the tasks that hold it alone. The supply counts
  the groups outside the catalogue by fault cap, and by kind under each cap. Pure. Design note
  176, part 1b.

  Background:
    Given these tasks with their required fixes:
      | id                                                          | fixes                                   |
      | [mobile_data_issue]airplane_mode_on[PERSONA:None]           | user toggle_airplane_mode               |
      | [mobile_data_issue]airplane_mode_on[PERSONA:Hard]           | user toggle_airplane_mode               |
      | [mobile_data_issue]unseat_sim_card[PERSONA:None]            | user reseat_sim_card                    |
      | [mobile_data_issue]data_usage_exceeded[PERSONA:None]        | assistant refuel_data                   |
      | [service_issue]lock_sim_card_pin[PERSONA:None]              | assistant transfer_to_human_agents      |
      | [mms_issue]airplane_mode_on\|unseat_sim_card[PERSONA:Easy]  | user toggle_airplane_mode, user reseat_sim_card |
      | [mms_issue]airplane_mode_on\|unseat_sim_card[PERSONA:Hard]  | user toggle_airplane_mode, user reseat_sim_card |
      | [mms_issue]unseat_sim_card\|data_usage_exceeded\|lock_sim_card_pin[PERSONA:None] | user reseat_sim_card, assistant refuel_data, assistant transfer_to_human_agents |
    And the catalogue holds "[mobile_data_issue]airplane_mode_on[PERSONA:None]"

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B176.7 A group the catalogue holds is never a pool group, under any persona
    When the supply is counted with caps 1, 2 and 3
    Then no group of the supply is "[mobile_data_issue]airplane_mode_on"

  Scenario: B176.7 The personas of one fault set are one group
    Then the group of "[mms_issue]airplane_mode_on|unseat_sim_card[PERSONA:Easy]" is "[mms_issue]airplane_mode_on|unseat_sim_card"
    And the group of "[mms_issue]airplane_mode_on|unseat_sim_card[PERSONA:Hard]" is "[mms_issue]airplane_mode_on|unseat_sim_card"
    When the supply is counted with caps 1, 2 and 3
    Then under cap 2 the supply holds 4 groups

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B176.8 A group's faults are its id's and a fault's kind comes from its fix alone
    Then the faults of "[mms_issue]airplane_mode_on|unseat_sim_card[PERSONA:Easy]" are "airplane_mode_on, unseat_sim_card"
    And the fault "airplane_mode_on" is of the kind "toggle"
    And the fault "unseat_sim_card" is of the kind "customer action"
    And the fault "data_usage_exceeded" is of the kind "line fix"
    And the fault "lock_sim_card_pin" is of the kind "transfer"

  Scenario: B176.8 The supply counts groups by cap and by kind
    When the supply is counted with caps 1, 2 and 3
    Then the supply reads:
      | cap | groups | toggle | customer action | line fix | transfer |
      | 1   | 3      | 0      | 1          | 1        | 1        |
      | 2   | 4      | 1      | 2          | 1        | 1        |
      | 3   | 5      | 1      | 3          | 2        | 2        |

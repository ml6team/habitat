Feature: Cases flow through the organisation's steps on one clock, and the process is measured
  A pure, seeded discrete-event simulation over the organisation map: arrivals per unit,
  routing by step and condition, agents and people as resources with calendars, rework,
  measures with start and complete times, and an OCEL 2.0 export. Two designs simulated with
  one seed meet the same cases. Design note 112.

  Background:
    Given a retail unit with a resolver of 2 agents and a supervisor of 1 person on office hours
    And steps: resolve on the resolver, then approve on the supervisor when "refund_eur > limits.refund_eur" with a limit of 100

  Scenario Outline: B112.1 A spec that does not fit the organisation is refused
    Given a simulation spec where <change>
    When the simulation is asked for
    Then it is refused naming "<field>"

    Examples:
      | change                                          | field          |
      | arrivals are set for the unit "warehouse"       | warehouse      |
      | a service time is set for the role "nobody"     | nobody         |
      | the supervisor's calendar is "night_shift"      | night_shift    |
      | retail's arrival rate is -1                     | arrivals       |
      | the rework chance of "resolve" is 1.5           | rework         |

  Scenario: B112.2 One seed gives two designs the same cases
    Given a simulation spec over 2 days with seed 7
    When the design and the design without its approval step are simulated
    Then both runs have the same arrivals and the same case attributes
    And simulating the design again gives an equal run

  Scenario: B112.3 A conditional step is visited exactly by the cases it holds for
    Given a simulation spec over 2 days with seed 3
    When the design is simulated
    Then the cases with refund_eur above 100 visit approve and the others do not

  Scenario: B112.4 A person step outside office hours waits for the next opening
    Given a simulation spec over 2 days with seed 3
    When the design is simulated
    Then no approve activity starts outside Monday to Friday, 09:00 to 17:00

  Scenario: B112.5 Waiting agrees with Erlang C on a long horizon
    Given a single agent step served by 3 agents at 70% utilisation with exponential service
    When it is simulated over 200 days with seed 11
    Then the mean waiting time is within 15% of the Erlang C value

  Scenario: B112.6 Lead time is touch plus waiting, and the measures hold together
    Given a simulation spec over 2 days with seed 5
    When the design is simulated and measured
    Then every case's lead time equals its touch time plus its waiting time
    And every role's utilisation is between 0 and 1
    And handoffs per case count the changes of role along each case

  Scenario: B112.7 Rework sends about its share of cases back
    Given a simulation spec over 20 days with seed 9 and a rework chance of 0.3 on "approve"
    When the design is simulated
    Then about 30% of completed approvals send the case back to resolve, within sampling error

  Scenario: B112.8 The run exports to OCEL 2.0
    Given a simulation spec over 2 days with seed 5
    When the design is simulated and exported to OCEL 2.0
    Then every activity has a start and a complete event related to its case and its role
    And the events' times are ISO 8601 and in order

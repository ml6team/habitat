Feature: Rounds run only inside experiments
  `habitat experiment` is the one way to run learning rounds. The commands, job kinds and
  Makefile targets that started rounds outside an experiment are gone, and a scheduler log
  written before keeps loading without ever starting what it queued. Design note 121.

  Scenario Outline: B121.1 The removed commands are not commands
    When "<command>" is called
    Then the CLI says there is no such command
    And nothing is written to any run or to the scheduler's log

    Examples:
      | command                                   |
      | habitat improve context --agent ava       |
      | habitat improve harness --agent ava       |
      | habitat improve lessons --agent ava       |
      | habitat improve environment --department retail |
      | habitat improve model --agent ava         |
      | habitat improve code --agent ava          |
      | habitat improve meta --kind gepa          |
      | habitat autopilot                         |
      | habitat jobs submit improve context       |
      | habitat jobs submit autopilot             |

  @checkout
  Scenario Outline: B121.1 The learn app runs no lessons or code round
    When the learn app is started with the command "<command>"
    Then it is refused as an unknown command

    Examples:
      | command |
      | lessons |
      | code    |

  Scenario: B121.2 A scheduler log from before keeps loading and never starts a removed kind
    Given a scheduler log recorded before note 121 holding a finished context round job, a queued harness round job, a running autopilot job and a queued gate job
    When the orchestrator reads it and ticks
    Then it lists all four jobs
    And the finished job keeps its recorded status
    And the queued and running jobs are cancelled with the reason "removed kind (note 121)"
    And none of them started

  @checkout
  Scenario: B121.3 No Makefile target starts a round
    When the Makefile is read
    Then no target calls "habitat improve", "habitat autopilot" or "jobs submit improve"
    And "make help" lists none of improve-context, improve-lessons, improve-harness, improve-environment, improve-model, improve-code, improve-meta and autopilot

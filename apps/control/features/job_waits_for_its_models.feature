Feature: A job waits for its models
  Models that stop answering say nothing about an experiment. The failure keeps its name
  through the retries, the job exits 77, and the orchestrator records it waiting, probes at a
  growing interval and resumes it from its log; its deadline still ends it. A spent budget,
  a request's own fault and a defect never wait. Design note 161.

  Scenario: B161.1 A spent gateway budget is never waited for
    Given a call that meets a key past its gateway budget
    When it is made with retries
    Then it was made once and the budget's failure is raised, not a models-away failure
    And a lab job stopped by it does not exit 77

  Scenario: B161.2 Every other failure exits as before
    Then a lab job stopped by a request's own fault exits 1
    And a lab job stopped by a service of the stack that stayed away exits 1
    And a lab job interrupted for a person exits 76
    And a lab job whose services or learner went away exits 75

  Scenario: B161.3 The deadline ends a wait
    Given an orchestrator running a layer experiment's job with a deadline
    When its attempt exits 77
    And the deadline passes while its probes fail
    Then the job has failed because its models never came back before its deadline
    And it used no attempt and is neither probed nor started again

  Scenario: B161.5 A waiting job is probed only when its probe is due
    Given an orchestrator running a job whose models are away
    When its attempt exits 77
    Then it is not probed before 30 seconds have passed
    When 30 seconds have passed and the probe fails
    Then the probe is recorded with what it found and the next is due 60 seconds later
    And the job was not started again

  Scenario: B161.9 A failure that outlasts its retries keeps its name
    Given a call whose models stay away
    When it is made with retries
    Then a models-away failure is raised that says it gave up after 5 attempts
    Given a call that a service of the stack keeps failing
    When it is made with retries
    Then a transient failure is raised that is not a models-away failure

  Scenario: B161.10 A lab job stopped because its models are away exits 77
    Then a lab job stopped by a models-away failure exits 77

  Scenario: B161.11 An attempt that exits 77 is recorded waiting, with its reason
    Given an orchestrator running a job whose models are away
    When its attempt exits 77 after its log ended on the failure
    Then the job is waiting with that failure as its reason
    And no failed attempt and no interruption is counted

  Scenario: B161.12 A probe that answers resumes the job
    Given an orchestrator running a job whose models are away
    When its attempt exits 77
    And 30 seconds have passed and the probe answers
    Then the job is started again under attempt 2 with no failed attempt

  Scenario: B161.15 The list shows a waiting job and why
    Given an orchestrator running a job whose models are away
    When its attempt exits 77 after its log ended on the failure
    And 30 seconds have passed and the probe fails
    Then habitat jobs list shows it waiting with the reason, its probe and the next one

  Scenario: B161.16 What a probe asks
    Given a job on the gateway whose profile reaches two backends, one with a known address
    When the gateway is not ready
    Then the probe reports the gateway and asks no backend
    When the gateway is ready and the known backend does not list its models
    Then the probe reports that backend
    When the gateway is ready and the known backend lists its models
    Then the probe says the routes answer and the backend without an address was not asked
    Given the same job calling its models directly
    When the known backend lists its models
    Then the probe says the routes answer and the gateway was not asked

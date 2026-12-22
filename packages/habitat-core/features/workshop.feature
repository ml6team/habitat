Feature: The workshop's rules for proposals, admission and retirement
  A bundle proposal changes one plugin for one harness-code cluster, with a manifest that cites
  it; a child is admitted only when it holds on a second, disjoint train minibatch; a plugin
  that never fired is retired from the frozen candidate. Pure. Design note 109 §4, §7, §8.

  Scenario: B109.1 A proposal for a cluster not routed to harness code is refused
    Given a round whose harness-code cluster is "c1" and whose context cluster is "c2"
    When a proposal's manifest cites "c2"
    Then it is refused naming "c2"

  Scenario: B109.1 A proposal citing an episode outside its cluster is refused
    Given a round whose harness-code cluster "c1" holds the episodes "t1" and "t2"
    When a proposal's manifest cites "c1" with the episodes "t1" and "t9"
    Then it is refused naming "t9"

  Scenario: B109.1 A proposal that changes two plugins is refused
    Given a parent bundle with the plugins "a" and "b"
    When a proposal changes "a" and "b"
    Then it is refused naming "one plugin"

  Scenario: B109.1 A proposal that rewrites a person's approved plugin is refused
    Given a parent bundle whose plugin "argument_repair" a person approved
    When a proposal rewrites "argument_repair"
    Then it is refused naming "approved"

  Scenario: B109.1 A kind the cluster's surface does not allow is refused
    Given a round whose harness-code cluster "c1" is a write_without_lookup
    When a proposal for "c1" is of the kind "result_shaping"
    Then it is refused naming "result_shaping"

  Scenario: B109.7 A child that loses on the second minibatch is not admitted
    Given a child that tied its parent on the reflected minibatch
    When it scores 1 against its parent's 2 on the second minibatch
    Then it is not admitted

  Scenario: B109.7 A child that holds on the second minibatch is admitted, and the minibatches are disjoint
    Given a child that beat its parent on the reflected minibatch
    When it scores 2 against its parent's 2 on the second minibatch at no more cost
    Then it is admitted
    And the second minibatch shares no task with the first or with the cluster's episodes

  Scenario: B109.10 A plugin that never fired is retired from the frozen candidate
    Given a best bundle with the plugins "find_order" and "lookup_before_write"
    And selection episodes in which only "lookup_before_write" changed anything
    When the frozen candidate is built
    Then it holds "lookup_before_write" only
    And the retirement of "find_order" is recorded

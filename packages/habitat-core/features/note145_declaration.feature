Feature: An environment declares what the town draws (design note 145 §2f)
  The town takes every name, count and shape from the environment's own declaration. Each new
  field is optional, so a declaration written before note 145 reads as it did.

  Scenario: B145.38 a department declares its function, its requester and its organisation
    Given a department declaring the function "finance", no requester and the organisation "Kestrel Works"
    Then the department reads the function "finance", no requester and the organisation "Kestrel Works"

  Scenario: B145.38 a department declared before note 145 reads as before
    Given a department declaring none of the new fields
    Then the department reads no function, a requester and no organisation

  Scenario: B145.33 an environment declares its vocabulary
    Given an environment declaring the vocabulary case "document" and source "inbox"
    Then the environment's vocabulary reads case "document" and source "inbox"

  Scenario: B145.33 a vocabulary renames only the nouns a deployment may rename
    Given an environment declaring the vocabulary agent "bot"
    Then the declaration is refused

  Scenario: B145.38 an agent may be assigned a look
    Given an agent manifest with the look "engineer"
    Then the agent's look is "engineer"
    Given an agent manifest without a look
    Then the agent has no look

  Scenario: B145.32 the back office's declaration loads
    Given the back office fixture's org.yaml and agents
    Then every department declares a function and no requester
    And its environment's vocabulary names its case "document"

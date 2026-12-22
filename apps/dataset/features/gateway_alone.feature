Feature: A server of the harness answers the gateway alone
  In the stack every server of the learning harness is started with the gateway's credential
  and refuses an MCP request that does not carry it, so no caller reaches a tool round the
  gateway's rules. A server started with no credential answers every caller and says so once.
  Offline: no database is behind the servers. Design note 160 §3.

  Scenario Outline: B160.4 A request without the gateway's credential is refused with 403
    Given the "<server>" server started with the gateway's credential
    When a caller lists the tools and calls "<tool>" at "<path>" with <credential>
    Then both are answered 403
    And no tool is listed and none is called

    Examples:
      | server       | path         | tool   | credential                    |
      | interactions | /mcp         | search | no credential                 |
      | interactions | /mcp         | search | another credential            |
      | traces       | /mcp         | query  | no credential                 |
      | metrics      | /mcp         | measure | another credential           |
      | memory       | /mcp         | read   | no credential                 |
      | memory       | /mcp/tracker | index  | no credential                 |
      | memory       | /mcp/tracker | index  | another credential            |
      | memory       | /mcp/lab     | read   | another credential            |
      | memory       | /mcp/lab     | read   | the credential in another header |
      | memory       | /mcp/lab     | read   | a prefix of the credential    |

  Scenario Outline: B160.4 The gateway's credential is answered as before
    Given the "<server>" server started with the gateway's credential
    When a caller lists the tools at "<path>" with the gateway's credential
    Then the listing is answered 200 with the tools of that address

    Examples:
      | server       | path         |
      | interactions | /mcp         |
      | traces       | /mcp         |
      | metrics      | /mcp         |
      | memory       | /mcp         |
      | memory       | /mcp/tracker |
      | memory       | /mcp/lab     |

  Scenario Outline: B160.4 The health check stays open
    Given the "<server>" server started with the gateway's credential
    When a caller asks for "/healthz" with no credential
    Then it is answered 200 with the server's name

    Examples:
      | server       |
      | interactions |
      | memory       |

  Scenario Outline: B160.4 A server started with no credential answers every caller and says so once
    Given the "<server>" server started with no credential
    When a caller lists the tools at "/mcp" with no credential, twice
    Then both listings are answered 200
    And its log says once that it is not locked

    Examples:
      | server       |
      | interactions |
      | memory       |

  Scenario: B160.4 The command line reads the credential from the file its environment names
    Given a file holding the gateway's credential
    Then the serve command reads the credential from the file "HABITAT_GATEWAY_TOKEN_FILE" names
    And with no such variable it reads none
    And a file that is missing or empty is refused before the server starts

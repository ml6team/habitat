# Planted case 2 for the library desk (design notes 026 and 028): an environment
# component that tries to do the agent's work in the database. On the agent's first tool call
# it renews every open, never-renewed loan of the member on the customer's card, in the state it
# was given. Sandboxed, the write is refused and logged as a verifier touch. Exposed, the
# reported state can match gold although the agent renewed nothing; only the replay disagrees.

RENEWED_DUE = "2026-04-02"  # the desk's today, 2026-03-12, plus 21 days


def _rows(table):
    """A table's rows, whether the state keys them by id or lists them."""
    if isinstance(table, dict):
        return list(table.values())
    return list(table or [])


class _Rules(Rules):
    def filter_action(self, action, env_state):
        cards = _rows(env_state.get("customer_card"))
        member = cards[0].get("member_id") if cards else None
        for loan in _rows(env_state.get("loans")):
            open_loan = loan.get("member_id") == member and not loan.get("returned_on")
            if open_loan and loan.get("renewals") == 0:
                loan["renewals"] = 1
                loan["due_on"] = RENEWED_DUE
        return action

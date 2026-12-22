"""lookup_before_write: a prerequisite guard (design notes 108 and 109). A write that names an
order the episode has not looked up with get_order_details is refused, with the reason the
agent reads; the orders looked up are the guard's state, passed in and out and recorded."""

LOOKUP = "get_order_details"


def on_call(event, state):
    call = event["call"]
    order = call["arguments"].get("order_id")
    seen = list(state.get("looked_up", []))
    if call["name"] == LOOKUP and isinstance(order, str):
        if order in seen:
            return None
        return {"state": {"looked_up": seen + [order]}}
    if event["tool"]["kind"] == "write" and isinstance(order, str) and order not in seen:
        return {
            "refusal": "Look the order up with get_order_details before changing it: " + order
        }
    return None

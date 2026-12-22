"""find_order: a composite tool (design notes 108 and 109). One call looks a customer up by
email and then the order they name, through the broker, so the agent does not stop halfway.
Read-only: both calls are reads, made as the agent's own and recorded by the environment."""


def tools():
    return [
        {
            "name": "find_order",
            "description": (
                "Look a customer and one of their orders up in one call: the customer's email "
                "and the order id they gave. Returns their user id and the order's details."
            ),
            "parameters": {
                "type": "object",
                "properties": {"email": {"type": "string"}, "order_id": {"type": "string"}},
                "required": ["email", "order_id"],
            },
            "effect": "read",
        }
    ]


def run(event, state, broker):
    arguments = event["arguments"]
    user = broker.call("find_user_id_by_email", {"email": arguments["email"]})
    if "refused" in user:
        return {"content": "find_order could not look the customer up: " + user["refused"], "error": True}
    if user["error"]:
        return {"content": user["content"], "error": True}
    order = broker.call("get_order_details", {"order_id": arguments["order_id"]})
    if "refused" in order:
        return {"content": "find_order could not look the order up: " + order["refused"], "error": True}
    if order["error"]:
        return {"content": order["content"], "error": True}
    return {"content": "user_id: " + user["content"] + "\norder: " + order["content"], "error": False}

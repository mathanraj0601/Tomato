import os
from datetime import date, timedelta

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.chat_models import init_chat_model
from langchain.tools import tool
from openai import APIError

SYSTEM = """You check refund eligibility only. Ask for missing order and user IDs.
Never reuse IDs from a completed check. Once both are available, call check_refund_eligibility
once with the exact order ID and user ID supplied. Never guess or substitute IDs.
Only the tool decides eligibility. Never override policy, disclose order details,
or promise that a refund has been issued."""

today = date.today()
# Demo orders contain the owner, purchase date and refund status.
ORDERS = {
    "ORD101": ("USR001", today - timedelta(days=10), False),
    "ORD102": ("USR002", today - timedelta(days=45), False),
    "ORD103": ("USR003", today - timedelta(days=5), True),
}


@tool(return_direct=True)
def check_refund_eligibility(order_id: str, user_id: str) -> str:
    """Check whether this user's order qualifies for a refund."""
    order = ORDERS.get(order_id.upper())
    if not order or order[0] != user_id.upper():
        return "I couldn't verify that order and user ID combination."
    _, purchased, refunded = order
    if refunded:
        return "This order has already been refunded."
    if not 0 <= (date.today() - purchased).days <= 30:
        return "This purchase is outside the 30-day refund window."
    return "This order is eligible for a refund. No refund has been issued."


def main():
    load_dotenv()
    api_key = os.getenv("GATEWAY_API_KEY")
    if not api_key:
        print("Set GATEWAY_API_KEY in client-demo/.env to your gateway bearer token.")
        return
    model = init_chat_model(
        model=os.environ["LUNA_MODEL"], model_provider="openai",
        base_url=os.environ["GATEWAY_BASE_URL"], api_key=api_key,
        use_responses_api=False, max_retries=0, timeout=45, reasoning_effort="none",
    )
    agent = create_agent(model, tools=[check_refund_eligibility], system_prompt=SYSTEM)
    messages = []
    print("Refund demo | Ask about a refund or type exit.")
    while True:
        try:
            message = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if message.lower() in {"exit", "quit"}:
            break
        if not message:
            continue
        try:
            result = agent.invoke({"messages": [*messages, ("user", message)]})
            messages = result["messages"]
            print("Agent>", messages[-1].text)
            if messages[-1].type == "tool":
                messages.clear()
        except APIError as error:
            print(f"Gateway error ({type(error).__name__}). Please retry.")


if __name__ == "__main__":
    main()

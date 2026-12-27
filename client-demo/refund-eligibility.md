# Refund eligibility

## Result

Recorded during a [refund agent](refund_agent.py) run against the deployed gateway.

```text
You> Check refund eligibility for order ORD101 and user USR001.
Agent> This order is eligible for a refund. No refund has been issued.
```

The mock order belongs to USR001, is 10 days old and has no prior refund. It falls within the 30-day window.

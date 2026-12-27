# Client demo

The demo uses the deployed Tomato API. For local testing set GATEWAY_BASE_URL to http://127.0.0.1:8000/v1.
From this folder in PowerShell, run the following once to create a local configuration.

```powershell
Copy-Item .env.example .env
```

Set GATEWAY_API_KEY in .env to a team key for the configured gateway.

```powershell
uv run --frozen python refund_agent.py
```

Try "Check refund eligibility for order ORD101 and user USR001." Type exit to quit.
The separate main.py routing examples use the same settings and send multiple
requests, so a 1 RPM key will encounter rate limits.

# Client demo

Run the refund agent with the Tomato dataplane listening on port 8000.
From this folder in PowerShell, run the following once to create a local configuration.

```powershell
Copy-Item .env.example .env
```

Set GATEWAY_API_KEY in .env to your team key. To reuse the original local
configuration, copy the original client .env instead of the template.

```powershell
uv run --frozen python refund_agent.py
```

Type exit to quit. The separate main.py examples retain the original client's
port 8001 and local test credential.

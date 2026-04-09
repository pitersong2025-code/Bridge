# Bridge

## Installed UV Tools

- `notebooklm-mcp-cli` v0.4.7 — MCP CLI for NotebookLM
  - Executables: `nlm`, `notebooklm-mcp`

### Installation

```bash
uv tool install notebooklm-mcp-cli
```

---

## Codex Auth Key Manager

Scripts for checking and renewing the OpenAI Codex CLI authorization token and
syncing it to a remote agent via SSH tunnel.

### Files

| File | Description |
|---|---|
| `check_codex_auth.py` | Reads `auth.json`, checks expiry, runs OAuth device-code flow if expired, optionally pushes the new token to a remote agent |
| `update_agent_auth.sh` | Opens the SSH tunnel automatically, then invokes `check_codex_auth.py` |

### Quick start

```bash
# Just check / renew (no agent update)
python3 check_codex_auth.py --auth-file "C:/Users/siloninyv/.codex/auth.json"

# Check, renew if needed, and push token to remote agent
# (establishes the tunnel automatically)
bash update_agent_auth.sh --auth-file "C:/Users/siloninyv/.codex/auth.json"

# Force token renewal even if current token is still valid
bash update_agent_auth.sh --force-refresh
```

### Manual tunnel + update

```bash
# 1. Open tunnel in a separate terminal
ssh -L 8181:localhost:81 deploy@155.212.230.131

# 2. Run auth check & agent update
python3 check_codex_auth.py \
  --auth-file "C:/Users/siloninyv/.codex/auth.json" \
  --agent-url http://localhost:8181 \
  --update-agent
```

### How it works

1. Reads `auth.json` and extracts the token.
2. Checks expiry via `expires_at` field **or** JWT `exp` claim.
   - Plain API keys (`sk-…`) are treated as non-expiring.
3. If expired:
   - Tries a silent **refresh_token** grant first.
   - Falls back to interactive **OAuth device code flow** (prints a URL to open in a browser).
4. Writes the renewed token back to `auth.json`.
5. If `--update-agent` / `--update-agent` flag is set, pushes the token to the
   agent's REST API at the specified `--agent-url`.

#!/usr/bin/env python3
"""
Codex Auth Key Checker and Renewal Script

Checks validity of the Codex auth token in ~/.codex/auth.json (or custom path).
If expired — starts OAuth device code flow, saves the new token, and optionally
updates a remote agent via HTTP API (accessible through an SSH tunnel).

Usage:
    python check_codex_auth.py
    python check_codex_auth.py --auth-file "C:/Users/siloninyv/.codex/auth.json"
    python check_codex_auth.py --auth-file "C:/Users/siloninyv/.codex/auth.json" \
                               --agent-url http://localhost:8181

SSH tunnel setup before running with --agent-url:
    ssh -L 8181:localhost:81 deploy@155.212.230.131
"""

import argparse
import base64
import json
import os
import sys
import time
import datetime
from pathlib import Path
from typing import Optional
import urllib.request
import urllib.parse
import urllib.error


# ── Constants ────────────────────────────────────────────────────────────────

DEFAULT_AUTH_PATHS = [
    Path(os.path.expandvars(r"%USERPROFILE%\.codex\auth.json")),   # Windows
    Path.home() / ".codex" / "auth.json",                          # Linux / macOS
]

# OpenAI OAuth endpoints (device code flow)
OPENAI_AUTH_URL    = "https://auth.openai.com/authorize"
OPENAI_TOKEN_URL   = "https://auth.openai.com/oauth/token"
OPENAI_DEVICE_URL  = "https://auth.openai.com/oauth/device/code"
OPENAI_CLIENT_ID   = "pdlLIX2Y72MIl2rhLhTE9VV9bN9pvTao"  # public Codex CLI client id
OPENAI_SCOPES      = "openid email profile offline_access"


# ── JWT helpers ───────────────────────────────────────────────────────────────

def _b64_decode(data: str) -> bytes:
    """Base64url decode with padding correction."""
    data += "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data)


def jwt_exp(token: str) -> Optional[int]:
    """Return the `exp` claim from a JWT, or None if not a JWT / no exp."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload = json.loads(_b64_decode(parts[1]))
        return payload.get("exp")
    except Exception:
        return None


# ── Auth file helpers ─────────────────────────────────────────────────────────

def find_auth_file() -> Optional[Path]:
    for p in DEFAULT_AUTH_PATHS:
        if p.exists():
            return p
    return None


def load_auth(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_auth(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"[OK] auth.json saved → {path}")


# ── Token validity check ──────────────────────────────────────────────────────

def token_is_valid(auth: dict) -> bool:
    """
    Returns True when the stored token is present and not expired.
    Supports:
      • expires_at  (int unix-ts or ISO-8601 string)
      • JWT exp claim in the token itself
      • Plain API keys (sk-…) — treated as never-expiring
    """
    token = (
        auth.get("access_token")
        or auth.get("token")
        or auth.get("api_key")
        or ""
    )

    if not token:
        print("[!] No token found in auth.json")
        return False

    # Plain API key — OpenAI / Codex keys that start with "sk-"
    if token.startswith("sk-"):
        print("[OK] API key detected (sk-…). API keys do not expire.")
        return True

    now = time.time()

    # Explicit expires_at field
    expires_at = auth.get("expires_at")
    if expires_at is not None:
        if isinstance(expires_at, (int, float)):
            exp_ts = float(expires_at)
        elif isinstance(expires_at, str):
            try:
                dt = datetime.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                exp_ts = dt.timestamp()
            except ValueError:
                exp_ts = None
        else:
            exp_ts = None

        if exp_ts is not None:
            remaining = exp_ts - now
            if remaining > 0:
                hrs = int(remaining // 3600)
                mins = int((remaining % 3600) // 60)
                print(f"[OK] Token valid for {hrs}h {mins}m")
                return True
            else:
                elapsed = now - exp_ts
                print(f"[!] Token expired {int(elapsed // 60)} minutes ago (expires_at field)")
                return False

    # JWT exp claim
    exp = jwt_exp(token)
    if exp is not None:
        remaining = exp - now
        if remaining > 0:
            hrs = int(remaining // 3600)
            mins = int((remaining % 3600) // 60)
            print(f"[OK] JWT token valid for {hrs}h {mins}m")
            return True
        else:
            elapsed = now - exp
            print(f"[!] JWT token expired {int(elapsed // 60)} minutes ago")
            return False

    print("[?] Cannot determine token expiry — assuming valid")
    return True


# ── OAuth device code flow ────────────────────────────────────────────────────

def _post_json(url: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def refresh_token(auth: dict) -> Optional[dict]:
    """Try to silently refresh using a stored refresh_token."""
    rt = auth.get("refresh_token")
    if not rt:
        return None
    print("[*] Trying silent token refresh …")
    try:
        result = _post_json(OPENAI_TOKEN_URL, {
            "grant_type":    "refresh_token",
            "client_id":     OPENAI_CLIENT_ID,
            "refresh_token": rt,
        })
        if "access_token" in result:
            print("[OK] Token refreshed successfully")
            return result
    except Exception as e:
        print(f"[!] Refresh failed: {e}")
    return None


def device_code_flow() -> Optional[dict]:
    """Interactive OAuth device code flow — shows URL for user to visit."""
    print("\n[*] Starting OAuth device code flow …")
    try:
        dc = _post_json(OPENAI_DEVICE_URL, {
            "client_id": OPENAI_CLIENT_ID,
            "scope":     OPENAI_SCOPES,
        })
    except Exception as e:
        print(f"[!] Failed to get device code: {e}")
        return None

    user_code        = dc.get("user_code", "")
    verification_uri = dc.get("verification_uri", dc.get("verification_url", ""))
    device_code      = dc.get("device_code", "")
    interval         = int(dc.get("interval", 5))
    expires_in       = int(dc.get("expires_in", 300))

    print("\n" + "=" * 60)
    print("  Authorization required")
    print(f"  Open this URL in your browser:\n\n  {verification_uri}\n")
    print(f"  Enter the code: {user_code}")
    print("=" * 60 + "\n")

    deadline = time.time() + expires_in
    while time.time() < deadline:
        time.sleep(interval)
        try:
            result = _post_json(OPENAI_TOKEN_URL, {
                "grant_type":  "urn:ietf:params:oauth:grant-type:device_code",
                "client_id":   OPENAI_CLIENT_ID,
                "device_code": device_code,
            })
            if "access_token" in result:
                print("[OK] Authorization successful!")
                return result
            error = result.get("error", "")
            if error == "authorization_pending":
                print("  … waiting for authorization …", end="\r")
                continue
            if error == "slow_down":
                interval += 5
                continue
            print(f"[!] OAuth error: {error} — {result.get('error_description', '')}")
            return None
        except urllib.error.HTTPError as e:
            body = e.read().decode()
            try:
                err = json.loads(body)
                if err.get("error") == "authorization_pending":
                    continue
                if err.get("error") == "slow_down":
                    interval += 5
                    continue
                print(f"[!] OAuth error: {err}")
                return None
            except Exception:
                print(f"[!] HTTP error {e.code}: {body}")
                return None
        except Exception as e:
            print(f"[!] Request error: {e}")
            return None

    print("[!] Authorization timed out")
    return None


# ── Agent settings update ─────────────────────────────────────────────────────

def update_agent(agent_url: str, token: str) -> bool:
    """
    Push the new token to the remote agent accessible via HTTP
    (e.g., through SSH tunnel ssh -L 8181:localhost:81 deploy@155.212.230.131).
    """
    endpoints = [
        f"{agent_url}/api/settings",
        f"{agent_url}/api/config",
        f"{agent_url}/settings",
        f"{agent_url}/config",
    ]
    payload = json.dumps({"codex_token": token, "auth_token": token}).encode()

    for ep in endpoints:
        try:
            req = urllib.request.Request(ep, data=payload, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", f"Bearer {token}")
            with urllib.request.urlopen(req, timeout=10) as resp:
                status = resp.getcode()
                body   = resp.read().decode()
                print(f"[OK] Agent updated ({ep}) → HTTP {status}: {body[:120]}")
                return True
        except urllib.error.HTTPError as e:
            print(f"[!] HTTP {e.code} at {ep}: {e.read().decode()[:120]}")
        except urllib.error.URLError as e:
            # Endpoint not found — try next one
            print(f"[!] Could not reach {ep}: {e.reason}")
        except Exception as e:
            print(f"[!] Error at {ep}: {e}")

    print("[!] Could not update agent — check that the SSH tunnel is active:")
    print("    ssh -L 8181:localhost:81 deploy@155.212.230.131")
    return False


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check and renew Codex auth token"
    )
    parser.add_argument(
        "--auth-file",
        metavar="PATH",
        help="Path to auth.json (default: %%USERPROFILE%%\\.codex\\auth.json or ~/.codex/auth.json)",
    )
    parser.add_argument(
        "--agent-url",
        metavar="URL",
        default="http://localhost:8181",
        help="Agent base URL, accessible via SSH tunnel (default: http://localhost:8181)",
    )
    parser.add_argument(
        "--update-agent",
        action="store_true",
        help="Push the (new) token to the remote agent via --agent-url",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Force token renewal even if the current token is still valid",
    )
    args = parser.parse_args()

    # ── Resolve auth file path ────────────────────────────────────────────────
    if args.auth_file:
        auth_path = Path(args.auth_file)
    else:
        auth_path = find_auth_file()
        if auth_path is None:
            # Default target path for new file creation
            if sys.platform == "win32":
                auth_path = Path(os.path.expandvars(r"%USERPROFILE%\.codex\auth.json"))
            else:
                auth_path = Path.home() / ".codex" / "auth.json"

    print(f"[*] Auth file: {auth_path}")

    # ── Load existing auth ────────────────────────────────────────────────────
    auth: dict = {}
    if auth_path.exists():
        try:
            auth = load_auth(auth_path)
            print("[*] Loaded existing auth.json")
        except json.JSONDecodeError as e:
            print(f"[!] auth.json is malformed: {e} — will re-authenticate")
    else:
        print("[!] auth.json not found — will authenticate from scratch")

    # ── Check validity ────────────────────────────────────────────────────────
    valid = not args.force_refresh and token_is_valid(auth)

    if not valid:
        print("\n[*] Token is missing or expired. Attempting renewal …\n")

        new_tokens = refresh_token(auth)

        if new_tokens is None:
            new_tokens = device_code_flow()

        if new_tokens is None:
            print("[ERROR] Could not obtain a new token. Aborting.")
            return 1

        # Merge new tokens into existing auth structure
        auth.update(new_tokens)

        # Normalise field names for Codex CLI compatibility
        if "access_token" in new_tokens and "token" not in auth:
            auth["token"] = new_tokens["access_token"]

        # Set / update expires_at from token response
        if "expires_in" in new_tokens and "expires_at" not in new_tokens:
            auth["expires_at"] = int(time.time()) + int(new_tokens["expires_in"])

        save_auth(auth_path, auth)

    # ── Update agent ──────────────────────────────────────────────────────────
    if args.update_agent:
        token = (
            auth.get("access_token")
            or auth.get("token")
            or auth.get("api_key")
            or ""
        )
        if token:
            update_agent(args.agent_url, token)
        else:
            print("[!] No token available to push to agent")

    print("\n[Done]")
    return 0


if __name__ == "__main__":
    sys.exit(main())

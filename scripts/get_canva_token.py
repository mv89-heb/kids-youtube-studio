"""Local CLI helper to obtain CANVA_REFRESH_TOKEN via OAuth2 PKCE for Render.

Usage:
    set CANVA_CLIENT_ID=...
    set CANVA_CLIENT_SECRET=...
    python scripts/get_canva_token.py

Requires a Canva Connect integration with redirect URI:
    http://127.0.0.1:8765/oauth/redirect
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

REDIRECT_URI = "http://127.0.0.1:8765/oauth/redirect"
SCOPES = "asset:read asset:write design:content:read design:content:write design:meta:read brandtemplate:content:read brandtemplate:meta:read profile:read"


def main() -> int:
    client_id = os.getenv("CANVA_CLIENT_ID", "").strip()
    client_secret = os.getenv("CANVA_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        print("[שגיאה] יש להגדיר קודם משתני סביבה CANVA_CLIENT_ID ו-CANVA_CLIENT_SECRET.")
        return 1

    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(24)

    params = urllib.parse.urlencode(
        {
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "scope": SCOPES,
            "response_type": "code",
            "client_id": client_id,
            "state": state,
            "redirect_uri": REDIRECT_URI,
        }
    )
    auth_url = f"https://www.canva.com/api/oauth/authorize?{params}"

    captured: dict[str, str] = {}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            captured["code"] = (qs.get("code") or [""])[0]
            captured["state"] = (qs.get("state") or [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h3>אישור Canva הושלם! ניתן לסגור חלון זה ולחזור למסוף.</h3>".encode("utf-8"))

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 8765), CallbackHandler)
    print(f"פותח דפדפן לאימות Canva...\nאם הדפדפן לא נפתח אוטומטית, פתח:\n{auth_url}\n")
    webbrowser.open(auth_url)
    server.handle_request()

    if captured.get("state") != state or not captured.get("code"):
        print("[שגיאה] לא התקבל קוד אישור תקין מ-Canva.")
        return 1

    basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    resp = requests.post(
        "https://api.canva.com/rest/v1/oauth/token",
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
            "code": captured["code"],
            "redirect_uri": REDIRECT_URI,
        },
        timeout=30,
    )
    resp.raise_for_status()
    tokens = resp.json()

    print("\n=== העתק את משתני הסביבה הבאים להגדרות Render ===")
    print(f"CANVA_CLIENT_ID={client_id}")
    print(f"CANVA_CLIENT_SECRET={client_secret}")
    print(f"CANVA_REFRESH_TOKEN={tokens.get('refresh_token', '')}")
    print("==================================================\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

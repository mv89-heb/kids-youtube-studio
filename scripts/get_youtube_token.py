"""Local CLI helper to obtain dedicated YOUTUBE_UPLOAD_* credentials from client_secrets.json.

Usage:
    python scripts/get_youtube_token.py path/to/client_secrets.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def main() -> int:
    secrets_arg = sys.argv[1] if len(sys.argv) > 1 else "client_secrets.json"
    secrets_path = Path(secrets_arg)

    if not secrets_path.exists():
        print(f"[שגיאה] הקובץ לא נמצא: {secrets_path}")
        print("שימוש: python scripts/get_youtube_token.py client_secrets.json")
        return 1

    flow = InstalledAppFlow.from_client_secrets_file(str(secrets_path), SCOPES)
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
    )

    if not creds.refresh_token:
        print(
            "[שגיאה] לא התקבל refresh_token. נסה להסיר הרשאה קודמת מחשבון Google ולהריץ שוב."
        )
        return 1

    raw = json.loads(secrets_path.read_text(encoding="utf-8"))
    client_block = raw.get("installed") or raw.get("web") or {}
    client_id = client_block.get("client_id", creds.client_id or "")
    client_secret = client_block.get("client_secret", creds.client_secret or "")

    print("\n=== העתק את משתני הסביבה הבאים להגדרות Render ===")
    print(f"YOUTUBE_UPLOAD_CLIENT_ID={client_id}")
    print(f"YOUTUBE_UPLOAD_CLIENT_SECRET={client_secret}")
    print(f"YOUTUBE_UPLOAD_REFRESH_TOKEN={creds.refresh_token}")
    print("YOUTUBE_UPLOAD_PROJECT_ID=הזן-כאן-את-Google-Cloud-Project-ID")
    print("==================================================\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

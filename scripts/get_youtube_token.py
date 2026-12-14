"""Local CLI helper to obtain the YouTube upload OAuth credentials.

Usage:
    python scripts/get_youtube_token.py path/to/client_secrets.json

The output names match the YOUTUBE_UPLOAD_* variables consumed by the app.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
REQUIRED_PROJECT_PREFIX = "mfk110-"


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
            "[שגיאה] לא התקבל refresh_token. נסה להסיר הרשאה קודמת "
            "מחשבון Google ולהריץ שוב."
        )
        return 1

    raw = json.loads(secrets_path.read_text(encoding="utf-8"))
    client_block = raw.get("installed") or raw.get("web") or {}
    client_id = client_block.get("client_id", creds.client_id or "")
    client_secret = client_block.get("client_secret", creds.client_secret or "")
    project_id = raw.get("project_id") or client_block.get("project_id") or ""

    print("\n=== משתני YouTube Upload עבור Render ===")
    print(f"YOUTUBE_UPLOAD_CLIENT_ID={client_id}")
    print(f"YOUTUBE_UPLOAD_CLIENT_SECRET={client_secret}")
    print(f"YOUTUBE_UPLOAD_REFRESH_TOKEN={creds.refresh_token}")

    if project_id.startswith(REQUIRED_PROJECT_PREFIX):
        print(f"YOUTUBE_UPLOAD_PROJECT_ID={project_id}")
    else:
        print(
            "YOUTUBE_UPLOAD_PROJECT_ID=<הזן את מזהה פרויקט Google Cloud "
            f"שמתחיל ב-{REQUIRED_PROJECT_PREFIX}>"
        )
        if project_id:
            print(
                "[הערה] project_id שנמצא בקובץ אינו עומד בקידומת הנדרשת; "
                "לא הועתק אוטומטית."
            )

    print("========================================\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

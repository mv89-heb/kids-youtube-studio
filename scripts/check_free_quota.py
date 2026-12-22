"""CLI preflight for a verified $0 provider/compute quota."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.provider_entitlements import require_free_quota


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    require_free_quota(args.prefix, args.model)
    print(f"Verified zero-cost quota for {args.prefix}/{args.model}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

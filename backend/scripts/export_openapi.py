"""Write docs/openapi.json, the public API description that the API Docs page
on bindarr.app shows (see bindarr/openapi.py for what's in it).

Run it from backend/ after changing a public route or the version:

    python scripts/export_openapi.py          # write the file
    python scripts/export_openapi.py --check  # fail if it's out of date

tests/test_openapi.py fails until the file matches the code again.
"""

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
OUT = BACKEND.parent / "docs" / "openapi.json"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bindarr-openapi-") as data:
        # Loading the app opens a data folder: a throwaway one, not a real
        # install's.
        os.environ["BINDARR_DATA_DIR"] = data
        sys.path.insert(0, str(BACKEND))
        from bindarr.openapi import build_spec, dump

        text = dump(build_spec())
        if "--check" in sys.argv[1:]:
            current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
            if current != text:
                print(f"{OUT} is out of date. Run: python scripts/export_openapi.py")
                return 1
            print(f"{OUT} is up to date.")
            return 0
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

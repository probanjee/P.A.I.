"""Windows desktop launcher. Run with pythonw.exe for a console-free window."""

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)

if sys.stdout is None or sys.stderr is None:
    (ROOT / "logs").mkdir(exist_ok=True)
    log = (ROOT / "logs" / "desktop_launcher.log").open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log

try:
    from desktop_identity import set_windows_app_identity

    set_windows_app_identity()
    from main import main

    main()
except Exception:
    traceback.print_exc()
    raise

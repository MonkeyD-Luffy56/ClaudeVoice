"""Runs every tests/test_*.py function called test_*. No packages needed: python tests/run.py

These need no microphone, screen, network or Claude, so they also run inside the sandbox (claude_voice/sandbox.py).
"""

import importlib.util
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def main() -> int:
    good = bad = 0
    for path in sorted(HERE.glob("test_*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception:
            traceback.print_exc()
            print(f"FAILED {path.name}: couldn't be loaded")
            bad += 1
            continue
        for name in [n for n in vars(module) if n.startswith("test_")]:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    getattr(module, name)(Path(tmp))
                good += 1
            except Exception:
                traceback.print_exc()
                print(f"FAILED {path.name}: {name}")
                bad += 1
    print(f"{good} passed, {bad} failed")
    return 1 if bad or not good else 0


if __name__ == "__main__":
    sys.exit(main())

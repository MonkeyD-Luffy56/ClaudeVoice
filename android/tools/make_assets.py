"""Exports Juniper's poses (the same sprite as on the PC) as small PNGs for the Android app, plus its icons."""

import json
import shutil
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from claude_voice.remote import POSES  # noqa: E402
from claude_voice.sprites import build_frame  # noqa: E402

out = ROOT / "android" / "assets" / "www" / "sprites"
out.mkdir(parents=True, exist_ok=True)
for name, kw in POSES.items():
    grid = build_frame(**kw)
    img = Image.new("RGBA", (len(grid[0]), len(grid)), (0, 0, 0, 0))
    for y, row in enumerate(grid):
        for x, c in enumerate(row):
            if c:
                img.putpixel((x, y), tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) + (255,))
    img.save(out / f"{name}.png")
(out / "poses.json").write_text(json.dumps(sorted(POSES)))
mob = ROOT / "claude_voice" / "mobile"
shutil.copy(mob / "icon-192.png", ROOT / "android" / "res" / "mipmap-xxxhdpi" / "ic_launcher.png")
Image.open(mob / "icon-192.png").resize((96, 96), Image.LANCZOS).save(ROOT / "android" / "res" / "mipmap-xhdpi" / "ic_launcher.png")
# notification icon: her silhouette in white
idle = Image.open(out / "idle.png")
mask = Image.new("RGBA", idle.size, (0, 0, 0, 0))
mask.paste((255, 255, 255, 255), mask=idle.split()[3])
mask.resize((idle.width * 2, idle.height * 2), Image.NEAREST).save(ROOT / "android" / "res" / "drawable" / "ic_stat.png")
print(len(POSES), "poses")

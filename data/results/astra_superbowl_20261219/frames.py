"""Read one sample per second for text recognition, fixed width 960 px."""

import subprocess
from pathlib import Path
from PIL import Image

Path("frames").mkdir(exist_ok=True)
for k in [
    "cadillac",
    "coinbase",
    "tmobile",
    "pepsi",
    "ai",
    "claude",
    "salesforce",
    "ring",
    "gemini",
    "oakley",
]:
    if not Path("frames", k + "000.png").exists():
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-threads",
                "2",
                "-i",
                k + ".mp4",
                "-vf",
                "fps=1,scale=960:-2",
                "-start_number",
                "0",
                "-n",
                "frames/" + k + "%03d.png",
            ],
            check=True,
        )
for k in ["JbsF1-IYL_c", "7vKCq52wWUY", "bHCRn9NZtPA"]:
    for page in Path(".").glob(k + "_1000_*.jpg"):
        im = Image.open(page)
        w, h = im.width // 3, 180
        for i in range(im.height // h * 3):
            x, y = i % 3 * w, i // 3 * h
            idx = int(page.stem.split("_")[-1]) * 9 + i
            dest = Path("frames", k + f"{idx:03d}.png")
            if not dest.exists():
                im.crop((x, y, x + w, y + h)).resize((w * 3, h * 3)).save(dest)

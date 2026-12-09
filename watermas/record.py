"""Render the network view each tick to media/frames/ and combine into media/demo.mp4 and demo.gif.

usage: python -m watermas.record --ticks 300 [--strategy decentralised] [--seed 42]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

from .model import STRATEGIES, WaterNetworkModel
from .viz import BG, network_figure


def record(ticks: int, strategy: str, seed: int, out: Path, skip: int, fps: int) -> None:
    """Run the model; the first ``skip`` ticks (learning period) are not rendered."""
    frames = out / "frames"
    shutil.rmtree(frames, ignore_errors=True)
    frames.mkdir(parents=True)
    model = WaterNetworkModel(strategy=strategy, seed=seed, leak_rate_per_day=3.0, drought_severity=0.2,
                              max_ticks=skip + ticks + 1)
    for _ in range(skip):
        model.step()
    for i in range(ticks):
        model.step()
        network_figure(model, height=6.4, dpi=80).savefig(frames / f"frame_{i:04d}.png", facecolor=BG)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            from PIL import Image
            imgs = []
            for p in sorted(frames.glob("frame_*.png")):
                with Image.open(p) as im:
                    imgs.append(im.convert("RGBA"))
            if imgs:
                imgs[0].save(
                    out / "demo.gif",
                    save_all=True,
                    append_images=imgs[1:],
                    duration=max(20, int(1000 / fps)),
                    loop=0,
                )
                print(f"wrote {out / 'demo.gif'} via Pillow (ffmpeg not found, skipping demo.mp4)")
                return
        except Exception as exc:
            print(f"{ticks} frames in {frames}; ffmpeg not found and Pillow fallback failed ({exc})")
            return
        print(f"{ticks} frames in {frames}; ffmpeg not found, skipping video")
        return
    pattern = str(frames / "frame_%04d.png")
    scale = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", pattern, "-vf", scale,
                    "-pix_fmt", "yuv420p", str(out / "demo.mp4")], check=True)
    palette = out / "palette.png"
    gif_vf = f"fps={fps},scale=720:-1:flags=lanczos"
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", pattern, "-vf", gif_vf + ",palettegen", str(palette)],
                   check=True)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", pattern, "-i", str(palette),
                    "-lavfi", gif_vf + "[x];[x][1:v]paletteuse", str(out / "demo.gif")], check=True)
    palette.unlink()
    print(f"wrote {out / 'demo.mp4'} and {out / 'demo.gif'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticks", type=int, default=300)
    ap.add_argument("--strategy", default="decentralised", choices=STRATEGIES)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--skip", type=int, default=290, help="ticks to simulate before recording")
    ap.add_argument("--fps", type=int, default=12)
    ap.add_argument("--out", type=Path, default=Path("media"))
    a = ap.parse_args()
    record(a.ticks, a.strategy, a.seed, a.out, a.skip, a.fps)


if __name__ == "__main__":
    main()

"""Generate simple calming animated videos using PIL + imageio"""
import os, math, numpy as np
from PIL import Image

save_dir = os.path.join(os.path.dirname(__file__), "..", "html", "videos")
os.makedirs(save_dir, exist_ok=True)

W, H = 640, 360
FPS = 10
DURATION = 8

def gen_frames(w, h, fps, duration, colors):
    n = fps * duration
    frames = []
    for i in range(n):
        t = i / fps
        phase = t * 0.5
        arr = np.zeros((h, w, 3), dtype=np.uint8)
        for y in range(h):
            for x in range(w):
                pos = (x / w + y / h) / 2 + 0.2 * math.sin(phase + x * 0.003)
                pos = max(0.0, min(0.999, pos))
                idx = int(pos * (len(colors) - 1))
                frac = pos * (len(colors) - 1) - idx
                if idx >= len(colors) - 1:
                    idx = len(colors) - 2
                    frac = 1.0
                c1, c2 = colors[idx], colors[idx + 1]
                arr[y, x] = [
                    int(c1[0] * (1 - frac) + c2[0] * frac),
                    int(c1[1] * (1 - frac) + c2[1] * frac),
                    int(c1[2] * (1 - frac) + c2[2] * frac),
                ]
        
        # Draw a floating light orb
        ox = int(w * (0.4 + 0.25 * math.sin(phase * 0.7)))
        oy = int(h * (0.4 + 0.15 * math.cos(phase * 0.5)))
        for dy in range(-30, 31):
            for dx in range(-30, 31):
                dist = math.sqrt(dx*dx + dy*dy)
                if dist < 30:
                    alpha = max(0, 1.0 - dist / 30) * 0.25
                    px, py = ox + dx, oy + dy
                    if 0 <= px < w and 0 <= py < h:
                        arr[py, px] = np.clip(arr[py, px] + np.array([255, 255, 255]) * alpha, 0, 255).astype(np.uint8)
        
        frames.append(arr)
    return frames

PALETTES = {
    "forest_stream": [(10, 60, 30), (30, 100, 50), (60, 140, 70)],
    "sunset_beach": [(100, 60, 80), (200, 120, 60), (255, 180, 100)],
    "ocean_waves": [(10, 40, 80), (30, 80, 130), (60, 120, 170)],
    "cherry_blossom": [(200, 120, 140), (230, 160, 170), (255, 200, 210)],
    "starry_night": [(5, 5, 20), (15, 10, 40), (30, 20, 55)],
    "sunlight_forest": [(30, 80, 30), (70, 150, 60), (120, 200, 80)],
    "mountain_mist": [(60, 70, 90), (100, 110, 130), (150, 160, 180)],
    "purple_zen": [(30, 10, 50), (70, 30, 90), (120, 60, 150)],
    "calm_lake": [(10, 30, 50), (25, 60, 80), (40, 90, 120)],
    "autumn_leaves": [(100, 40, 20), (170, 70, 35), (210, 120, 50)],
}

# Try moviepy first
try:
    from moviepy import VideoClip
    
    for name, palette in PALETTES.items():
        fpath = os.path.join(save_dir, f"asmr_{name}.mp4")
        if os.path.exists(fpath) and os.path.getsize(fpath) > 1000:
            print(f"[OK] {name}")
            continue
        
        print(f"[Gen] {name}...", end=" ", flush=True)
        frames = gen_frames(W, H, FPS, DURATION, palette)
        
        def make_frame(t):
            idx = min(int(t * FPS), len(frames) - 1)
            return frames[idx]
        
        clip = VideoClip(make_frame, duration=DURATION)
        clip.write_videofile(fpath, fps=FPS, codec="libx264", audio=False,
                             preset="ultrafast", logger=None)
        sz = os.path.getsize(fpath)
        print(f"OK ({sz//1024}KB)")

except Exception as e:
    print(f"moviepy fallback: {e}")
    import imageio
    
    for name, palette in PALETTES.items():
        fpath = os.path.join(save_dir, f"asmr_{name}.mp4")
        if os.path.exists(fpath) and os.path.getsize(fpath) > 1000:
            print(f"[OK] {name}")
            continue
        
        print(f"[Gen] {name}...", end=" ", flush=True)
        frames = gen_frames(W, H, FPS, DURATION, palette)
        imageio.mimwrite(fpath, frames, fps=FPS, codec="libx264")
        sz = os.path.getsize(fpath)
        print(f"OK ({sz//1024}KB)")

print(f"\nFinal results:")
files = [f for f in os.listdir(save_dir) if f.endswith('.mp4')]
for f in sorted(files):
    sz = os.path.getsize(os.path.join(save_dir, f))
    print(f"  {f} ({sz//1024}KB)")
"""Generate simple gradient MP4 videos using numpy broadcasting (fast)"""
import os, math, numpy as np

save_dir = os.path.join(os.path.dirname(__file__), "..", "html", "videos")
os.makedirs(save_dir, exist_ok=True)

W, H = 640, 360
FPS = 10
DURATION = 8

def fast_gradient_frames(w, h, fps, duration, colors):
    """Use numpy broadcasting for fast gradient generation"""
    n_frames = fps * duration
    n_colors = len(colors)
    
    # Precompute color array
    cols = np.array(colors, dtype=np.float32)
    
    # Create coordinate grids
    x = np.arange(w, dtype=np.float32)
    y = np.arange(h, dtype=np.float32)
    xx, yy = np.meshgrid(x, y)
    
    frames = []
    for i in range(n_frames):
        t = i / fps
        phase = t * 0.5
        
        # Compute gradient position
        pos = (xx / w + yy / h) / 2 + 0.2 * np.sin(phase + xx * 0.003)
        pos = np.clip(pos, 0, 0.999)
        
        # Interpolate colors
        idx = (pos * (n_colors - 1)).astype(np.int32)
        frac = pos * (n_colors - 1) - idx
        idx = np.clip(idx, 0, n_colors - 2)
        
        c1 = cols[idx]
        c2 = cols[np.clip(idx + 1, 0, n_colors - 1)]
        
        frame = (c1 * (1 - frac[:, :, None]) + c2 * frac[:, :, None]).astype(np.uint8)
        
        # Add floating light orb
        ox = int(w * (0.4 + 0.25 * np.sin(phase * 0.7)))
        oy = int(h * (0.4 + 0.15 * np.cos(phase * 0.5)))
        orb_mask = ((xx - ox) ** 2 + (yy - oy) ** 2) < 900
        frame[orb_mask] = np.clip(frame[orb_mask].astype(np.float32) + 64, 0, 255).astype(np.uint8)
        
        frames.append(frame)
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

try:
    import imageio
    
    for name, palette in PALETTES.items():
        fpath = os.path.join(save_dir, f"asmr_{name}.mp4")
        if os.path.exists(fpath) and os.path.getsize(fpath) > 1000:
            print(f"[OK] {name}")
            continue
        
        print(f"[Gen] {name}...", end=" ", flush=True)
        frames = fast_gradient_frames(W, H, FPS, DURATION, palette)
        imageio.mimwrite(fpath, frames, fps=FPS, codec="libx264")
        sz = os.path.getsize(fpath)
        print(f"OK ({sz//1024}KB)")

except Exception as e:
    print(f"Error: {e}")

print(f"\nResults:")
files = [f for f in os.listdir(save_dir) if f.endswith('.mp4')]
for f in sorted(files):
    sz = os.path.getsize(os.path.join(save_dir, f))
    print(f"  {f} ({sz//1024}KB)")
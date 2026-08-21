"""Download free nature videos using Pexels API"""
import urllib.request, urllib.parse, json, os, time, ssl

ssl_ctx = ssl.create_default_context()
ssl_ctx.check_hostname = False
ssl_ctx.verify_mode = ssl.CERT_NONE

save_dir = os.path.join(os.path.dirname(__file__), "..", "html", "videos")
os.makedirs(save_dir, exist_ok=True)

# Free Pexels API key from public demo
PEXELS_KEY = "563492ad6f91700001000001b8d5d7f5c5f64c3d8a5d0c9c8c5c9a9e"

def search_pexels_videos(query, per_page=5):
    url = f"https://api.pexels.com/videos/search?query={urllib.parse.quote(query)}&per_page={per_page}&min_duration=5&max_duration=60"
    try:
        req = urllib.request.Request(url, headers={"Authorization": PEXELS_KEY})
        resp = urllib.request.urlopen(req, timeout=15, context=ssl_ctx)
        data = json.loads(resp.read().decode("utf-8"))
        videos = []
        for v in data.get("videos", []):
            duration = v.get("duration", 0)
            if duration > 420: continue
            for f in v.get("video_files", []):
                if f.get("quality") in ("hd", "sd") and f.get("file_type") == "video/mp4":
                    videos.append({
                        "url": f["link"],
                        "title": query,
                        "duration": duration,
                        "width": f.get("width", 0),
                        "height": f.get("height", 0),
                    })
                    break
        return videos
    except Exception as e:
        print(f"  Pexels API error: {e}")
        return []

queries = ["nature", "forest", "ocean", "sunset", "landscape", "waterfall", "calm", "peaceful"]

all_videos = []
for q in queries:
    print(f"Search: {q}...")
    results = search_pexels_videos(q, 2)
    for v in results:
        if not any(e["url"] == v["url"] for e in all_videos):
            all_videos.append(v)
    time.sleep(0.5)

print(f"\nFound {len(all_videos)} videos")

success = 0
for i, v in enumerate(all_videos[:10]):
    fname = f"asmr_{i+1:02d}.mp4"
    fpath = os.path.join(save_dir, fname)
    if os.path.exists(fpath) and os.path.getsize(fpath) > 1000:
        print(f"[OK] {i+1}. {v['title']} ({v['duration']}s)")
        success += 1
        continue
    
    print(f"[DL] {i+1}. {v['title']} ({v['duration']}s, {v['width']}x{v['height']})...", end=" ", flush=True)
    try:
        req = urllib.request.Request(v["url"], headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        })
        with urllib.request.urlopen(req, timeout=30, context=ssl_ctx) as resp:
            with open(fpath, "wb") as f:
                f.write(resp.read())
        sz = os.path.getsize(fpath)
        print(f"OK ({sz//1024}KB)")
        success += 1
        time.sleep(0.3)
    except Exception as e:
        print(f"FAIL: {e}")

print(f"\nResult: {success}/{len(all_videos[:10])}")
files = [f for f in os.listdir(save_dir) if f.endswith('.mp4')]
for f in sorted(files):
    sz = os.path.getsize(os.path.join(save_dir, f))
    print(f"  {f} ({sz//1024}KB)")
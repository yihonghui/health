"""Download positive ASMR nature videos using yt-dlp"""
import subprocess, os

save_dir = os.path.join(os.path.dirname(__file__), "..", "html", "videos")
os.makedirs(save_dir, exist_ok=True)

# Positive nature ASMR keywords to search on YouTube
searches = [
    "ytsearch4:nature relaxation calming video no music",
    "ytsearch4:peaceful nature scenery relaxing 4k video",
    "ytsearch4:forest stream relaxing nature sounds",
]

ytdl_opts = {
    "format": "mp4[height<=720][filesize<50M]",
    "outtmpl": os.path.join(save_dir, "%(title)s_%(id)s.%(ext)s"),
    "quiet": True,
    "no_warnings": True,
    "extract_flat": False,
    "max_downloads": 10,
    "match_filter": "duration < 420",  # < 7 minutes
}

try:
    import yt_dlp
    with yt_dlp.YoutubeDL(ytdl_opts) as ydl:
        for search in searches:
            print(f"Search: {search}")
            try:
                ydl.download([search])
            except Exception as e:
                print(f"  Error: {e}")
except ImportError:
    print("yt-dlp not available")

print("\n=== Downloaded files ===")
files = [f for f in os.listdir(save_dir) if f.endswith('.mp4')]
for f in sorted(files):
    sz = os.path.getsize(os.path.join(save_dir, f))
    print(f"  {f} ({sz//1024}KB)")
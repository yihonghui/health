"""
从免费视频网站下载积极向上的自然放松短视频（<7分钟）
来源：Pixabay (CC0协议，可商用无需署名)
"""
import urllib.request, urllib.parse, json, os, time

SAVE_DIR = os.path.join(os.path.dirname(__file__), "..", "html", "videos")
os.makedirs(SAVE_DIR, exist_ok=True)

# 下面的 videos 列表是从各种来源收集的免费自然视频
# 先通过 Pixabay API 搜索获取真实可用的下载链接
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "")
if not PIXABAY_API_KEY:
    print("[警告] 未设置 PIXABAY_API_KEY 环境变量，将使用备用视频列表")
    print("       如需使用API搜索，请设置环境变量：set PIXABAY_API_KEY=你的密钥")

def search_pixabay_videos(query, per_page=5):
    """搜索 Pixabay 免费视频"""
    url = f"https://pixabay.com/api/videos/?key={PIXABAY_API_KEY}&q={urllib.parse.quote(query)}&per_page={per_page}&safesearch=true"
    try:
        resp = urllib.request.urlopen(url, timeout=10)
        data = json.loads(resp.read().decode("utf-8"))
        videos = []
        for hit in data.get("hits", []):
            # 取中等大小视频
            v = hit.get("videos", {})
            medium = v.get("medium", {})
            small = v.get("small", {})
            tiny = v.get("tiny", {})
            video_url = medium.get("url") or small.get("url") or tiny.get("url")
            if video_url:
                duration = hit.get("duration", 0)
                if duration <= 420:  # 7分钟内
                    videos.append({
                        "url": video_url,
                        "title": hit.get("tags", "放松视频").split(",")[0].strip(),
                        "duration": duration,
                        "page_url": hit.get("pageURL", "")
                    })
        return videos
    except Exception as e:
        print(f"  Pixabay API 搜索失败: {e}")
        # 提供预置的默认视频列表作为备用
        return get_fallback_videos()

def get_fallback_videos():
    """备用视频列表（Pixabay CDN上的公开免费视频）"""
    return [
        {"url": "https://cdn.pixabay.com/video/2023/09/18/182682_tiny.mp4", "title": "海滩日落", "duration": 20, "page_url": ""},
        {"url": "https://cdn.pixabay.com/video/2023/07/04/169193_tiny.mp4", "title": "森林溪流", "duration": 30, "page_url": ""},
        {"url": "https://cdn.pixabay.com/video/2023/09/30/184257_tiny.mp4", "title": "海浪拍岸", "duration": 18, "page_url": ""},
        {"url": "https://cdn.pixabay.com/video/2023/10/14/185242_tiny.mp4", "title": "雨滴落入水潭", "duration": 20, "page_url": ""},
        {"url": "https://cdn.pixabay.com/video/2023/06/08/161249_tiny.mp4", "title": "阳光森林", "duration": 15, "page_url": ""},
    ]

def download_video(video_info):
    url = video_info["url"]
    title = video_info["title"]
    # 根据URL生成唯一文件名
    filename = f"asmr_{hash(url) % 10000}.mp4"
    filepath = os.path.join(SAVE_DIR, filename)
    
    if os.path.exists(filepath):
        print(f"  [已存在] {title}")
        return filename
    
    print(f"  [下载] {title} ({video_info.get('duration', '?')}秒) ...", end=" ", flush=True)
    try:
        urllib.request.urlretrieve(url, filepath)
        size = os.path.getsize(filepath)
        print(f"完成 ({size/1024:.0f}KB)")
        time.sleep(0.3)
        return filename
    except Exception as e:
        print(f"失败: {e}")
        return None

def main():
    print("=" * 50)
    print("[下载] 积极向上的自然放松 ASMR 视频")
    print(f"[保存] {SAVE_DIR}")
    print("=" * 50)
    
    # 搜索不同类型的放松视频
    queries = [
        "nature relaxation landscape",
        "waterfall forest peaceful",
        "sunset beach ocean calm",
        "stars night sky meditation",
        "flowers garden spring beautiful",
        "rain water drops relaxing",
        "snow winter peaceful serene",
        "mountain clouds aerial view",
    ]
    
    all_videos = []
    for q in queries:
        print(f"\n[搜索] {q} ...")
        videos = search_pixabay_videos(q, per_page=3)
        for v in videos:
            # 去重
            if not any(existing["url"] == v["url"] for existing in all_videos):
                all_videos.append(v)
        time.sleep(0.5)
    
    print(f"\n[找到] {len(all_videos)} 个视频")
    
    # 下载视频
    success = 0
    fail = 0
    downloaded_files = []
    for v in all_videos[:15]:  # 最多下载15个
        filename = download_video(v)
        if filename:
            downloaded_files.append((filename, v["title"], v.get("duration", 0)))
            success += 1
        else:
            fail += 1
    
    print("\n" + "=" * 50)
    print(f"[结果] {success} 成功, {fail} 失败")
    
    # 列出下载的文件
    files = [f for f in os.listdir(SAVE_DIR) if f.endswith('.mp4')]
    print(f"\n[videos] 目录文件列表 ({len(files)}个):")
    for f in sorted(files):
        size = os.path.getsize(os.path.join(SAVE_DIR, f))
        print(f"  [文件] {f} ({size/1024:.0f}KB)")

if __name__ == "__main__":
    main()
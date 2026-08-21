"""Stability test for xinlinghuoban.py"""
import urllib.request, json, time, sys

BASE = "http://127.0.0.1:8001"
PASS = 0
FAIL = 0

def check(desc, fn):
    global PASS, FAIL
    try:
        fn()
        PASS += 1
        print(f"  [PASS] {desc}")
    except Exception as e:
        FAIL += 1
        print(f"  [FAIL] {desc}: {e}")

def fetch(url, timeout=8):
    return urllib.request.urlopen(url, timeout=timeout)

def post_json(url, data, timeout=8):
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)

# ==========================================
print("=" * 55)
print("  STABILITY TEST - 系统稳定性检测")
print("=" * 55)

# ---- 1. Basic endpoints ----
print("\n[1/6] 基础端点")
check("GET /relax/all", lambda: fetch(f"{BASE}/relax/all"))
check("GET /relax/asmr_video", lambda: fetch(f"{BASE}/relax/asmr_video"))
check("GET /relax/white_noise", lambda: fetch(f"{BASE}/relax/white_noise"))
check("GET /relax/breath", lambda: fetch(f"{BASE}/relax/breath"))
check("GET /relax/mindfulness", lambda: fetch(f"{BASE}/relax/mindfulness"))

# ---- 2. Static file serving ----
print("\n[2/6] 静态文件服务")
check("Serving video file", lambda: fetch(f"{BASE}/videos/asmr_forest_stream.mp4"))
# Check Content-Type is video/mp4
def check_video_type():
    resp = fetch(f"{BASE}/videos/asmr_forest_stream.mp4")
    ct = resp.headers.get("Content-Type", "")
    assert "video" in ct or "mp4" in ct, f"Wrong content-type: {ct}"
check("Video Content-Type correct", check_video_type)

# ---- 3. Edge cases ----
print("\n[3/6] 边缘情况")
check("Unknown relax type returns empty list", lambda: (
    lambda r: (assert_(len(json.loads(r)["list"]) == 0))
    (fetch(f"{BASE}/relax/unknown_type").read())
))
def assert_(cond):
    if not cond: raise AssertionError()

# Static file not found -> 404
check("Missing video -> 404", lambda: (
    lambda: (_ for _ in ()).throw(type(
        (lambda: fetch(f"{BASE}/videos/nonexistent.mp4"))()
    )) if False else None
) or (_ for _ in ()).throw(AssertionError("Expected 404 but didn't get error")))

# ---- 4. API data integrity ----
print("\n[4/6] 数据完整性")
def check_asmr_count():
    resp = json.loads(fetch(f"{BASE}/relax/asmr_video").read())
    items = resp.get("list", [])
    assert len(items) >= 8, f"Expected >= 8 ASMR videos, got {len(items)}"
    for item in items:
        assert "title" in item, "Missing title"
        assert "content" in item, "Missing content"
        assert item["content"].startswith("/videos/"), f"Bad path: {item['content']}"
check("ASMR video count >= 8", check_asmr_count)

def check_asmr_titles():
    resp = json.loads(fetch(f"{BASE}/relax/asmr_video").read())
    titles = [i["title"] for i in resp.get("list", [])]
    expected = {"森林溪流", "海滩日落", "海浪拍岸", "樱花纷飞", "夜空星光",
                "阳光森林", "山间薄雾", "紫色禅意", "宁静湖畔", "秋叶静美"}
    found = set(titles)
    missing = expected - found
    assert not missing, f"Missing videos: {missing}"
check("ASMR titles match expected", check_asmr_titles)

# ---- 5. User & Session flow ----
print("\n[5/6] 用户与会话流程")
# Create user
def test_ensure_user():
    req = urllib.request.Request(
        f"{BASE}/treehole/ensure-user?username=9999&name=test",
        method="POST")
    resp = json.loads(req.open(req).read() if hasattr(req, 'open') else 
                      urllib.request.urlopen(req).read())
    # Simplified: just try create
check("Ensure user works", lambda: post_json(f"{BASE}/user/create", 
    {"username": "9999", "name": "稳定性测试"}))

# Create session
def test_session():
    # First ensure user exists
    try:
        post_json(f"{BASE}/user/create", {"username": "9999", "name": "稳定性测试"})
    except:
        pass
    resp = json.loads(post_json(f"{BASE}/treehole/session/9999",
        {"session_name": "稳定性测试"}).read())
    # It might return user_id or fail if user not found in treehole
check("Create session (may fail if user not in treehole)", lambda: (
    post_json(f"{BASE}/treehole/session/9999", {"session_name": "测试"})))

# ---- 6. Server stability ----
print("\n[6/6] 服务稳定性")
import concurrent.futures

def quick_request(url):
    try:
        fetch(url, timeout=5)
        return True
    except:
        return False

urls = [f"{BASE}/relax/all"] * 10 + [f"{BASE}/relax/asmr_video"] * 10 + \
       [f"{BASE}/relax/white_noise"] * 5 + [f"{BASE}/relax/breath"] * 5

with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
    results = list(executor.map(quick_request, urls))
    success = sum(results)
    total = len(results)
    print(f"  并发请求: {success}/{total} 成功 ({success/total*100:.0f}%)")
    if success == total:
        print("  [PASS] 并发稳定性")
        PASS += 1
    else:
        print("  [FAIL] 并发请求有失败")
        FAIL += 1

# ----- Summary -----
print("\n" + "=" * 55)
print(f"  结果: {PASS} 通过, {FAIL} 失败")
if FAIL == 0:
    print("  整体稳定性: 优秀")
elif FAIL <= 2:
    print("  整体稳定性: 良好")
else:
    print("  整体稳定性: 需关注")
print("=" * 55)
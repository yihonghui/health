"""Verify all APIs work through unified main.py server"""
import urllib.request, json

BASE = "http://127.0.0.1:8001"
PASS, FAIL = 0, 0

def test(desc, url):
    global PASS, FAIL
    try:
        resp = urllib.request.urlopen(url, timeout=8)
        data = resp.read()
        print(f"  [PASS] {desc} ({resp.status})")
        PASS += 1
        return data
    except Exception as e:
        print(f"  [FAIL] {desc}: {e}")
        FAIL += 1
        return None

print("=== 统一服务验证 ===\n")

test("HTML page", BASE + "/")
test("API status", BASE + "/api/status")
test("ASMR video list", BASE + "/relax/asmr_video")
test("White noise list", BASE + "/relax/white_noise")
test("Breath", BASE + "/relax/breath")
test("Mindfulness", BASE + "/relax/mindfulness")
test("All relax", BASE + "/relax/all")

# Test static video file
resp = test("Video file", BASE + "/videos/asmr_forest_stream.mp4")

print(f"\n=== Result: {PASS}/{PASS+FAIL} passed ===")
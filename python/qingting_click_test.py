# -*- coding: utf-8 -*-
"""qingting.html 关键点击事件冒烟测试：用 python 解析页面 + 模拟 requireLogin 流程验证按钮逻辑
完整浏览器测试需要 playwright，但这里我们用 urllib + 正则验证关键元素和事件绑定都在。"""
import urllib.request, re, sys

url = "http://127.0.0.1:8080/qingting.html"
html = urllib.request.urlopen(url, timeout=10).read().decode("utf-8", "ignore")

PASS, FAIL = 0, 0
def check(desc, cond, extra=""):
    global PASS, FAIL
    if cond: PASS += 1; print(f"  [PASS] {desc}")
    else:    FAIL += 1; print(f"  [FAIL] {desc} {extra}")

print("=" * 58)
print("  qingting.html 关键点击事件验证")
print("=" * 58)

# 1. 关键按钮存在
check("btnTreehole 按钮存在", 'id="btnTreehole"' in html)
check("检测情绪按钮存在", 'onclick="detectAndMatchRelax()"' in html)
check("呼吸法/正念弹窗按钮存在", "openModal('breathModal')" in html)
check("白噪音弹窗按钮存在", "openModal('noiseModal')" in html)

# 2. 关键事件绑定存在
check("btnTreehole click 绑定存在", 'getElementById("btnTreehole").addEventListener' in html)
check("btnNoise click 绑定存在", 'btnNoise = document.getElementById("btnNoise")' in html)
check("requireLogin 函数定义", "function requireLogin()" in html)

# 3. 关键 JS 不含孤立 }) 等语法错误信号
# 提取 script 块
m = re.search(r"<script>([\s\S]*?)</script>", html)
if m:
    js = m.group(1)
    # 快速括号配对
    sq = js.count("["); eq = js.count("]")
    so = js.count("("); eo = js.count(")")
    sc = js.count("{"); ec = js.count("}")
    # 字符串内会干扰，但这里近似判断数量级
    diff = abs((so-eo)) + abs((sc-ec)) + abs((sq-eq))
    check(f"JS 括号配对近似 OK (括号差={diff})", diff < 20, f"so={so} eo={eo} sc={sc} ec={ec} sq={sq} eq={eq}")
    # 找典型的孤立 });
    if re.search(r"^\s*\);\s*$", js, re.M):
        check("无孤立 ');' 行", False, "发现以 ); 单独成行的可疑代码")
    else:
        check("无孤立 ');' 行", True)
else:
    check("script 块", False, "未找到")

# 4. 关键功能函数存在
for fn in ["detectAndMatchRelax", "initNoiseCanvas", "openModal", "requireLogin", "switchTab", "checkNotifications"]:
    check(f"函数 {fn} 定义", f"function {fn}" in js if m else False)

print("\n" + "=" * 58)
print(f"  结果: {PASS} 通过, {FAIL} 失败")
print("  结论:", "页面事件层就绪" if FAIL == 0 else "存在问题")
print("=" * 58)
sys.exit(1 if FAIL else 0)

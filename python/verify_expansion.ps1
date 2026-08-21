$ErrorActionPreference = "Stop"
$BASE = "http://127.0.0.1:8080"

Write-Host "===== 1. 知识库搜索召回 ====="
foreach ($kw in @("ADHD", "考试焦虑", "产后抑郁", "酒精依赖", "广场恐惧", "躯体变形")) {
    $enc = [System.Uri]::EscapeDataString($kw)
    try {
        $r = Invoke-RestMethod -Uri "$BASE/coach/kb/items?limit=3&offset=0&search=$enc" -TimeoutSec 30
        $titles = ($r.items | ForEach-Object { $_.title }) -join " | "
        Write-Host "  [$kw] total=$($r.total) -> $titles"
    } catch {
        Write-Host "  [$kw] ERR: $($_.Exception.Message)"
    }
}

Write-Host ""
Write-Host "===== 2. 准备树洞会话 ====="
$u = Invoke-RestMethod -Method Post -Uri "$BASE/treehole/ensure-user?username=20240101&name=%E6%B5%8B%E8%AF%95%E5%90%8C%E5%AD%A6" -TimeoutSec 15
$uid = $u.user_id
$sessBody = @{ session_name = "知识库扩充验证" } | ConvertTo-Json
$sess = Invoke-RestMethod -Method Post -Uri "$BASE/treehole/session/$uid" -ContentType "application/json" -Body $sessBody -TimeoutSec 15
$sid = $sess.session_id
Write-Host "  uid=$uid sid=$sid"

Write-Host ""
Write-Host "===== 3. 树洞非流式医嘱声明 ====="
foreach ($q in @("我总在考试前就心慌，是不是考试焦虑", "我怀疑自己有ADHD，上课完全集中不了注意力", "产后总是想哭是不是产后抑郁")) {
    $body = @{ session_id = $sid; content = $q } | ConvertTo-Json
    try {
        $r = Invoke-RestMethod -Method Post -Uri "$BASE/treehole/chat/$uid" -ContentType "application/json" -Body $body -TimeoutSec 180
        $has = if ($r.ai_reply -like "*遵医嘱*") { "是" } else { "否" }
        $tail = $r.ai_reply.Substring([Math]::Max(0, $r.ai_reply.Length - 42))
        Write-Host "  [$($q.Substring(0,12))...] 含遵医嘱: $has | 尾部: $tail"
    } catch {
        Write-Host "  [$($q.Substring(0,12))...] ERR: $($_.Exception.Message)"
    }
}

Write-Host ""
Write-Host "===== 4. 树洞流式医嘱声明 ====="
$q = "我最近老是担心自己生病，反复检查身体，会不会是躯体变形障碍"
$body = @{ session_id = $sid; content = $q } | ConvertTo-Json
try {
    $resp = Invoke-WebRequest -Method Post -Uri "$BASE/treehole/chat/stream/$uid" -ContentType "application/json" -Body $body -TimeoutSec 180 -UseBasicParsing
    $text = $resp.Content
    $has = if ($text -like "*遵医嘱*") { "是" } else { "否" }
    $tail = $text.Substring([Math]::Max(0, $text.Length - 150)) -replace "\s+", " "
    Write-Host "  [$($q.Substring(0,12))...] SSE含遵医嘱: $has"
    Write-Host "  SSE尾部: $tail"
} catch {
    Write-Host "  ERR: $($_.Exception.Message)"
}

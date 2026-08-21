# patch_qt_personality.py - Add personality test JS to qingting.html
filepath = "D:/qingting/huang/html/qingting.html"

with open(filepath, "r", encoding="utf-8") as f:
    content = f.read()

new_js = '''
        /* ==================== 人格测试 ==================== */
        const personalityQuestions = [
            {q: "面对学习任务时，你更倾向于：", options: ["制定详细计划，按步骤推进", "先开始，边做边调整", "需要有人带着我做", "看心情和状态"]},
            {q: "考试前你通常：", options: ["提前充分复习", "考前突击复习", "边学边玩，考试再说", "焦虑失眠但还是在玩"]},
            {q: "你觉得自己是：", options: ["目标特别清晰的人", "有一些方向但不确定", "走一步看一步", "经常改变主意"]},
            {q: "遇到挫折（如考试失利）你：", options: ["分析原因，调整方法再战", "情绪内耗很久才恢复", "假装没事但该干嘛干嘛", "找人倾诉或发泄"]},
            {q: "你的学习节奏是：", options: ["早起+规律作息", "夜猫子+考前爆肝", "间歇性踌躇满志", "学五分钟就玩手机"]},
            {q: "你更希望老师/教练是：", options: ["严格规划型，给我清晰路径", "启发引导型，让我自主探索", "亦师亦友型，能聊人生", "放养型，别烦我"]},
            {q: "你认为自己未来规划更偏向：", options: ["考研深造，继续读书", "考公考编，求稳定", "直接就业，搞钱要紧", "还没想清楚，在探索"]},
            {q: "你的压力来源主要是：", options: ["自我要求太高", "同辈压力/攀比", "家庭和父母期待", "不知道压力在哪，迷茫"]}
        ];

        function openPersonalityTest() {
            const container = document.getElementById('questionsContainer');
            let html = '';
            personalityQuestions.forEach((q, idx) => {
                html += '<div style="margin-bottom:16px;padding:14px;background:#f0fdf4;border-radius:12px;">';
                html += '<div style="font-weight:600;margin-bottom:10px;color:#14532d;">第'+(idx+1)+'题：'+q.q+'</div>';
                q.options.forEach((opt, oi) => {
                    html += '<label style="display:block;margin:6px 0;cursor:pointer;font-size:14px;color:#166534;"><input type="radio" name="pq'+idx+'" value="'+oi+'" style="margin-right:8px;"> '+opt+'</label>';
                });
                html += '</div>';
            });
            container.innerHTML = html;
            document.getElementById('personalityQuestions').style.display = 'block';
            document.getElementById('personalityResult').style.display = 'none';
        }

        async function submitPersonalityTest() {
            const answers = [];
            for (let i = 0; i < personalityQuestions.length; i++) {
                const sel = document.querySelector('input[name="pq'+i+'"]:checked');
                if (!sel) { alert('请完成第'+(i+1)+'题'); return; }
                answers.push(parseInt(sel.value));
            }
            const btn = document.getElementById('personalitySubmitBtn');
            btn.disabled = true; btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> AI分析中...';
            try {
                const userId = await ensureCoachUser();
                const resp = await requestJson(API.coach+'/coach/plan/personality_test/'+userId, {
                    method:"POST", body:JSON.stringify({answers, questions: personalityQuestions.map(q=>q.q)})
                });
                document.getElementById('personalityQuestions').style.display='none';
                document.getElementById('personalityResult').style.display='block';
                document.getElementById('personalityResultContent').innerHTML='<div style="line-height:1.8;font-size:14px;">'+escapeHtml(resp.analysis||'分析完成！')+'</div>';
            } catch(err) { alert('提交失败：'+err.message); }
            finally { btn.disabled=false; btn.innerHTML='<i class="fa-solid fa-paper-plane"></i> 提交测试'; }
        }

        function retryPersonalityTest() { openPersonalityTest(); }

        async function generatePlanFromPersonality() {
            const resultDiv = document.getElementById('personalityResultContent');
            resultDiv.innerHTML = '<div class="typing-indicator"><span></span><span></span><span></span></div>';
            try {
                const userId = await ensureCoachUser();
                const data = await requestJson(API.coach+'/coach/plan/ai/'+userId);
                document.getElementById('resultModalTitle').textContent='我的专属成长规划';
                document.getElementById('resultModalBody').innerHTML='<div style="line-height:1.8;color:#166534;font-size:14px;">'+escapeHtml(data.plan||'暂无规划数据')+'</div>';
                closeModal('personalityTestModal');
                openModal('resultModal');
            } catch(err) { resultDiv.innerHTML='<span style="color:#dc2626;">生成失败：'+err.message+'</span>'; }
        }

'''

# Insert before /* ==================== 考公考研规划 ==================== */
marker = "        /* ==================== 考公考研规划 ===================="
if marker in content:
    content = content.replace(marker, new_js + marker, 1)
    print("OK: personality test JS inserted into qingting.html")
else:
    print("ERROR: marker not found")

with open(filepath, "w", encoding="utf-8") as f:
    f.write(content)
print("Done")

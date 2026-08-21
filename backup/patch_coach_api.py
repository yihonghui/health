# patch_coach_api.py - Add personality test API endpoints to coach_main.py
import json

filepath = "D:/qingting/huang/python/coach_main.py"

with open(filepath, "r", encoding="utf-8") as f:
    content = f.read()

marker = "# ==================== 初始化数据表 ===================="

new_apis = '''class PersonalityTestReq(BaseModel):
    answers: list[int]
    questions: list[str]

@app.post("/coach/plan/personality_test/{user_id}", summary="保存人格测试结果并AI分析")
def save_personality_test(user_id: int, req: PersonalityTestReq, db: Session = Depends(get_db)):
    user = db.query(CoachUser).get(user_id)
    if not user:
        raise HTTPException(404, detail="用户不存在")
    # 构建问答文本
    qa_text = ""
    questions_text = ["学习任务时更倾向于：制定详细计划按步骤推进 / 先开始边做边调整 / 需要有人带着我做 / 看心情和状态",
                     "考试前你通常：提前充分复习 / 考前突击复习 / 边学边玩考试再说 / 焦虑失眠但还是在玩",
                     "你觉得自己是：目标特别清晰 / 有一些方向但不确定 / 走一步看一步 / 经常改变主意",
                     "遇到挫折你：分析原因调整方法再战 / 情绪内耗很久才恢复 / 假装没事该干嘛干嘛 / 找人倾诉或发泄",
                     "你的学习节奏：早起规律作息 / 夜猫子考前爆肝 / 间歇性踌躇满志 / 学五分钟就玩手机",
                     "更希望老师/教练是：严格规划型 / 启发引导型 / 亦师亦友型 / 放养型",
                     "未来规划偏向：考研深造 / 考公考编求稳定 / 直接就业搞钱 / 还没想清楚在探索",
                     "压力来源主要是：自我要求太高 / 同辈压力攀比 / 家庭和父母期待 / 不知道压力在哪很迷茫"]
    for i, a in enumerate(req.answers):
        if i < len(questions_text):
            qa_text += f"Q{i+1}: {questions_text[i]} -> 选了第{a+1}个选项\\n"
        elif i < len(req.questions):
            qa_text += f"Q{i+1}: {req.questions[i]} -> 选了第{a+1}个选项\\n"
    # 调用AI分析
    analysis = ""
    if DASHSCOPE_AVAILABLE:
        try:
            prompt = "你是一个专业的学生成长分析师。根据以下人格测试问卷结果，用1-2句话总结该考生的学习人格类型，再用2-3句话给出针对性的成长规划建议方向。回答简洁自然。\\n\\n" + qa_text
            resp = Generation.call(model="qwen-turbo", messages=[{"role": "user", "content": prompt}], result_format="message", temperature=0.7)
            if resp.status_code == 200:
                analysis = resp.output.choices[0].message.content
            else:
                analysis = "分析完成，建议结合个人兴趣制定规划。"
        except Exception as e:
            print(f"[人格测试] AI分析异常: {e}")
            analysis = "分析完成（AI暂时不可用）。"
    else:
        analysis = "测试完成（AI服务未就绪），建议根据个人兴趣制定规划方向。"
    # 存数据库
    import json as _json
    test_record = PersonalityTestDB(user_id=user_id, answers=_json.dumps(req.answers), analysis=analysis)
    db.add(test_record)
    db.commit()
    return {"analysis": analysis, "test_id": test_record.id}

@app.get("/coach/plan/personality_test/{user_id}", summary="获取最新人格测试结果")
def get_personality_test(user_id: int, db: Session = Depends(get_db)):
    test = db.query(PersonalityTestDB).filter(PersonalityTestDB.user_id == user_id).order_by(PersonalityTestDB.id.desc()).first()
    if not test:
        return {"analysis": "", "answers": []}
    return {"analysis": test.analysis, "answers": json.loads(test.answers)}

'''

if marker in content:
    content = content.replace(marker, new_apis + marker, 1)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)
    print("OK: personality test APIs inserted")
else:
    print("ERROR: marker not found, trying alternative...")
    marker2 = "# 初始化数据表"
    if marker2 in content:
        content = content.replace(marker2, new_apis + marker2, 1)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)
        print("OK: personality test APIs inserted (alt)")
    else:
        print("FAILED: no marker found")

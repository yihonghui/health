import requests
import json

print("=== 测试青听平台登录功能 ===\n")

# 测试登录
data = {'username': '20240101', 'password': '123456'}
try:
    r = requests.post('http://localhost:8080/login', data=data)
    print(f'登录状态: {r.status_code}')
    if r.status_code == 200:
        result = r.json()
        print('登录成功!')
        print(f"Token: {result.get('access_token', '')[:30]}...")
        print(f"角色: {result.get('role')}")
        print(f"用户名: {result.get('username')}")
        print(f"真实姓名: {result.get('real_name')}")
        print(f"成长档案ID: {result.get('growth_profile_id')}")
        
        # 测试使用token访问profile
        token = result.get('access_token')
        if token:
            headers = {'Authorization': f'Bearer {token}'}
            r2 = requests.get('http://localhost:8080/profile', headers=headers)
            print(f"\n获取profile状态: {r2.status_code}")
            if r2.status_code == 200:
                profile = r2.json()
                print('Profile获取成功!')
                print(f"用户名: {profile.get('username')}")
                print(f"角色: {profile.get('role')}")
    
    else:
        print(f'登录失败: {r.text}')
        
except Exception as e:
    print(f'请求异常: {e}')

print("\n=== 测试完成 ===")

青听平台启动说明
================

方式一：命令行启动（推荐，与 Docker/Nginx 部署保持一致）
    cd d:\qingting\huang\qingtingshiwu\qingting\huang\python
    python -m uvicorn main:app --host 127.0.0.1 --port 8080

方式二：双击一键启动脚本
    一键启动青听平台.bat  /  一键启动服务.bat

访问地址
    http://127.0.0.1:8080/login.html

测试账号
    学生:    20240101 / 123456
    辅导员:  T001    / 123456

更多部署说明见项目根目录 deploy.sh / docker-compose.yml

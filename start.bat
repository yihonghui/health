@echo off
cd /d d:\qingting\huang\qingtingshiwu\qingting\huang
python -m uvicorn python.main:app --host 0.0.0.0 --port 8080
pause
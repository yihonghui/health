import os, sys, subprocess, time, webbrowser
os.chdir(os.path.dirname(os.path.abspath(__file__)))
subprocess.Popen([sys.executable, "-m", "uvicorn", "python.main:app", "--host", "0.0.0.0", "--port", "8000"], creationflags=0x08000000)
time.sleep(6)
webbrowser.open("http://localhost:8000/login.html")

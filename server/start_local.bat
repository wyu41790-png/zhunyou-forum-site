@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo 已自动创建 .env（默认 MOCK_PAY=true 演练模式）
)
echo 正在启动「自由与美·科研朋友圈」报名支付本地服务...
echo 启动后浏览器访问：http://127.0.0.1:8088
echo 管理员导出报名表：http://127.0.0.1:8088/api/admin/export.csv?token=zhunyou-admin-2027
echo.
"C:\Users\25178\AppData\Local\Programs\Python\Python312\python.exe" -m uvicorn app:app --host 127.0.0.1 --port 8088
pause

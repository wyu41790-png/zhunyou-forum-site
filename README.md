# 自由与美·科研朋友圈 — 2027 寒假论坛官网（含在线报名与动态扫码支付）

首届「自由与美·科研朋友圈 — AI 时代下硕博生成长论坛」（2027.01.16—17 · 北京）官方站点，包含：
- **静态官网前端**：根目录 `index.html` + `assets/`（零构建依赖，原生 HTML/CSS/JS）
- **轻量报名支付后端**：`server/`（Python FastAPI + SQLite，支持 80 席位防超卖、微信支付 Native v3 & 支付宝当面付动态二维码、回调自动核销、飞书到账通知、一键导出 Excel/CSV）

---

## 目录结构

```text
.
├── index.html               # 官网主页（内置三步式报名→动态扫码→凭证弹窗）
├── assets/                  # 已压缩优化的高清插画、Logo、OG 封面与二维码
└── server/
    ├── app.py               # FastAPI 后端入口（默认监听 8088）
    ├── pay_providers.py     # 微信 Native v3 / 支付宝当面付 / Mock 演练适配器
    ├── requirements.txt     # Python 依赖清单
    ├── .env.example         # 环境变量配置模板（复制为 .env 使用）
    ├── nginx.forum.conf     # Nginx 反代参考配置（/ 静态，/api/ -> 127.0.0.1:8088）
    └── start_local.bat      # Windows 本地一键启动联调脚本
```

---

## 一、本地 1 分钟体验全流程（演练模式 `MOCK_PAY=true`）

1. 双击 `server/start_local.bat`（或命令行执行）：
   ```bash
   cd server
   pip install -r requirements.txt
   cp .env.example .env
   uvicorn app:app --host 127.0.0.1 --port 8088
   ```
2. 浏览器打开 `http://127.0.0.1:8088`，点击「在线报名并锁定席位」即可完整体验：
   **填表 → 动态生成订单专属二维码 → 一键模拟扫码付款 → 自动出电子凭证并入库**。
3. 导出报名登记表（Excel 可直接打开）：
   `http://127.0.0.1:8088/api/admin/export.csv?token=zhunyou-admin-2027`

---

## 二、服务器部署规范（给管理员 / @DSH Superagent）

1. **静态文件**：仓库根目录部署至 `/var/www/zhunyou-forum-site`（入口 `index.html`）。
2. **启动 Python 后端（systemd 或 supervisor 守护）**：
   ```bash
   cd /var/www/zhunyou-forum-site/server
   pip install -r requirements.txt
   cp .env.example .env   # 填入正式商户号与强 ADMIN_TOKEN
   uvicorn app:app --host 127.0.0.1 --port 8088
   ```
3. **配置 Nginx 反向代理**：参考 `server/nginx.forum.conf`，将 `https://forum.werdenai.com/api/` 转发到 `http://127.0.0.1:8088/api/`。

---

## 三、切换正式收款（商户号下号后仅需改 `server/.env`）

将 `server/.env` 中 `MOCK_PAY=true` 改为 `MOCK_PAY=false`，按已获批渠道填入对应参数并重启后端即可：
- **微信支付 Native v3**：填 `WECHAT_ENABLED=true`、`WECHAT_APPID`、`WECHAT_MCHID`、`WECHAT_SERIAL_NO`、`WECHAT_APIV3_KEY`，将商户私钥放入 `server/certs/apiclient_key.pem`。
- **支付宝当面付**：填 `ALIPAY_ENABLED=true`、`ALIPAY_APPID`，将应用私钥与支付宝公钥放入 `server/certs/`。
- **飞书自动播报（可选）**：填入群自定义机器人 `FEISHU_WEBHOOK_URL`，每笔到账自动推群提醒。
- ⚠️ `server/.env`、`server/certs/` 与 `server/data/orders.db` 已加入 `.gitignore`，切勿提交至公开仓库。

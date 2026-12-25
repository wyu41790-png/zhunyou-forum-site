# 「自由与美·科研朋友圈」微信小程序 5 分钟上线清单

本小程序（AppID：`wx2f4c8df269fda4b1`）与官网 `https://forum.werdenai.com/` 共用同一套后端接口与数据库（80 席位防超卖、`/admin.html` 实时看板与微信支付 `0.6%` 商户直连完全同步）。

## 第 1 步：微信小程序后台配置 2 处（2 分钟）
登录 `https://mp.weixin.qq.com/`（用小程序 `wx2f4c8df269fda4b1` 账号）：
1. **获取 AppSecret**：「开发管理 → 开发设置 → 开发者 ID → 小程序密钥 AppSecret」→ 生成并复制（**发给服务器管理员写入 `/etc/zhunyou-forum/.env` 的 `WECHAT_APPSECRET=`**）；
2. **添加合法请求域名**：「开发管理 → 开发设置 → 服务器域名 → `request合法域名`」→ 填入：
   - **`https://forum.werdenai.com`**
3. **确认服务类目**：「设置 → 基本设置 → 服务类目」→ 如尚未设置，添加 **`商业服务 > 会展服务`**（或与营业执照经营范围一致的会议/学术服务类目）。

## 第 2 步：在微信开发者工具导入并上传（2 分钟）
1. 下载安装官方「微信开发者工具」（`developers.weixin.qq.com/miniprogram/dev/devtools/download.html`）；
2. 点击 **「导入项目」**，目录选本文件夹 `miniprogram/`，AppID 自动识别为 `wx2f4c8df269fda4b1`；
3. 预览确认主页展示正常后，点击右上角 **「上传」**（版本号填 `1.0.0`，备注填 `首届寒假论坛报名与缴费`）；
4. 回到 `mp.weixin.qq.com → 管理 → 版本管理 → 开发版本`，点 **「提交审核」**（通常 2～24 小时过审），过审后点 **「发布」**！

## 第 3 步：上线后开启官网一键直跳（10 秒）
小程序点「发布」后，让运维在服务器 `/etc/zhunyou-forum/.env` 补上这两行并重启 `uvicorn`：
```env
WECHAT_APPSECRET=你的小程序AppSecret
WECHAT_MP_ENABLED=true
```
生效后：
- 手机打开 `https://forum.werdenai.com/` 填表提交 → 直接出现 **「打开微信小程序一键支付 →」**，1 秒拉起原生微信收银台；
- 公众号文章、朋友圈海报、聊天卡片里也可以直接放**小程序码**，微信内长按识别 1 秒进小程序报名付款！

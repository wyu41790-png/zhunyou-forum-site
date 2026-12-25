# -*- coding: utf-8 -*-
"""
One-click WeChat Pay Native v3 live smoke test (charges ¥0.01).
Usage:
  1. Fill server/.env (WECHAT_ENABLED=true, WECHAT_APPID, WECHAT_MCHID, WECHAT_SERIAL_NO, WECHAT_APIV3_KEY)
  2. Put apiclient_key.pem into server/certs/apiclient_key.pem
  3. Run: python test_wechat_order.py
"""
import asyncio
import secrets
import webbrowser
from pathlib import Path
from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parent
load_dotenv(SERVER_DIR / ".env")

from pay_providers import WeChatNativeV3, make_qr_data_uri  # noqa: E402


async def main():
    wx = WeChatNativeV3()
    print("Checking WeChat Pay config...")
    print("  APPID    :", wx.appid or "(MISSING)")
    print("  MCHID    :", wx.mchid or "(MISSING)")
    print("  SERIAL_NO:", wx.serial_no or "(MISSING)")
    print("  APIV3_KEY:", f"len={len(wx.apiv3_key)} (need 32)")
    key_file = SERVER_DIR / wx.priv_path if not Path(wx.priv_path).is_absolute() else Path(wx.priv_path)
    print("  KEY_FILE :", key_file, "EXISTS=" + str(key_file.exists()))

    if not wx.is_ready() or not key_file.exists():
        print("\n❌ 配置未齐，请先补全 server/.env 并把 apiclient_key.pem 放进 server/certs/ 目录。")
        return

    order_no = f"ZYTEST{secrets.token_hex(4).upper()}"
    notify_url = "https://forum.werdenai.com/api/pay/wechat/notify"
    print(f"\nCalling WeChat Native v3 API for ¥0.01 test order: {order_no} ...")
    code_url = await wx.create_native_order(
        order_no=order_no,
        total_fen=1,
        description="准有科技-科研朋友圈支付连通测试(0.01元)",
        notify_url=notify_url,
    )
    print(f"\n✅ 下单成功！微信官方返回 code_url = {code_url}")
    qr_uri = make_qr_data_uri(code_url)
    preview = SERVER_DIR / "data" / "test_wx_qr.html"
    preview.parent.mkdir(parents=True, exist_ok=True)
    preview.write_text(
        f"""<!doctype html><meta charset="utf-8"><title>微信支付 0.01 元实测码</title>
<body style="font-family:sans-serif;text-align:center;padding:48px;background:#F5F0E6;color:#171B1E;">
<h2>✅ 微信支付 Native v3 接口已打通！</h2>
<p>测试单号：<code>{order_no}</code> ｜ 金额：<strong>¥0.01</strong>（收款主体：准有科技）</p>
<div style="display:inline-block;background:#fff;padding:20px;border:1px solid #C2B6A1;margin:20px 0;">
  <img src="{qr_uri}" style="width:260px;height:260px;display:block;" />
</div>
<p style="color:#655D52;font-size:14px;">拿出手机微信扫一扫，能弹出「准有科技 ¥0.01」付款页即 100% 实测成功！</p>
</body>""",
        encoding="utf-8",
    )
    print(f"正在打开测试付款码页面：{preview}")
    webbrowser.open(preview.as_uri())


if __name__ == "__main__":
    asyncio.run(main())

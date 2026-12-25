# -*- coding: utf-8 -*-
"""
Payment provider adapters for 自由与美·科研朋友圈:
  1. MockPayProvider  — Zero-credential sandbox/demo flow (MOCK_PAY=true)
  2. WeChatNativeV3   — Official WeChat Pay Native v3 (RSA-SHA256 + AES-256-GCM notify)
  3. AlipayF2F        — Official Alipay Face-to-Face Precreate (RSA2)
"""
from __future__ import annotations

import base64
import io
import json
import os
import secrets
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Tuple

import httpx
import qrcode
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def make_qr_data_uri(payload: str) -> str:
    """Render any payment code_url into a crisp PNG data URI (zero external frontend CDN)."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#171B1E", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _load_pem_text(path_str: str) -> bytes:
    p = Path(path_str)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent / p
    return p.read_bytes()


class WeChatMiniProgram:
    """WeChat Mini Program API helper: code2session + URL Scheme for mobile web -> MP jump."""

    API_BASE = "https://api.weixin.qq.com"
    _token_cache: Dict[str, Any] = {"token": "", "expires_at": 0.0}

    def __init__(self) -> None:
        self.appid = os.getenv("WECHAT_APPID", "").strip()
        self.appsecret = os.getenv("WECHAT_APPSECRET", "").strip()

    def is_ready(self) -> bool:
        return bool(self.appid and self.appsecret)

    def is_jump_enabled(self) -> bool:
        return self.is_ready() and os.getenv("WECHAT_MP_ENABLED", "false").lower() == "true"

    async def code2session(self, js_code: str) -> str:
        if not self.is_ready():
            raise RuntimeError("后端尚未配置 WECHAT_APPSECRET，请将小程序 AppSecret 写入 .env。")
        url = f"{self.API_BASE}/sns/jscode2session"
        params = {
            "appid": self.appid,
            "secret": self.appsecret,
            "js_code": js_code,
            "grant_type": "authorization_code",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params=params)
        data = resp.json()
        openid = data.get("openid")
        if not openid:
            raise RuntimeError(f"微信登录凭证校验失败: {data.get('errmsg', data)}")
        return openid

    async def get_access_token(self) -> str:
        now = time.time()
        if self._token_cache["token"] and now < self._token_cache["expires_at"] - 120:
            return self._token_cache["token"]
        if not self.is_ready():
            raise RuntimeError("后端尚未配置 WECHAT_APPSECRET")
        url = f"{self.API_BASE}/cgi-bin/token"
        params = {"grant_type": "client_credential", "appid": self.appid, "secret": self.appsecret}
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params=params)
        data = resp.json()
        token = data.get("access_token")
        if not token:
            raise RuntimeError(f"获取小程序 access_token 失败: {data.get('errmsg', data)}")
        self._token_cache["token"] = token
        self._token_cache["expires_at"] = now + int(data.get("expires_in", 7200))
        return token

    async def generate_url_scheme(self, path: str, query: str) -> str:
        """Generate a short-lived weixin://dl/business/?t=... URL Scheme to launch the Mini Program."""
        token = await self.get_access_token()
        url = f"{self.API_BASE}/wxa/generatescheme?access_token={token}"
        env_ver = os.getenv("WECHAT_MP_ENV_VERSION", "release").strip() or "release"
        payload = {
            "jump_wxa": {
                "path": path.lstrip("/"),
                "query": query,
                "env_version": env_ver,
            },
            "is_expire": True,
            "expire_type": 1,
            "expire_interval": 1,
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
        data = resp.json()
        openlink = data.get("openlink")
        if not openlink:
            raise RuntimeError(f"生成小程序跳转链接失败: {data.get('errmsg', data)}")
        return openlink


class WeChatNativeV3:
    """WeChat Pay v3 Native order creation + official callback verification & decryption."""

    API_BASE = "https://api.mch.weixin.qq.com"

    def __init__(self) -> None:
        self.appid = os.getenv("WECHAT_APPID", "").strip()
        self.mchid = os.getenv("WECHAT_MCHID", "").strip()
        self.serial_no = os.getenv("WECHAT_SERIAL_NO", "").strip()
        self.apiv3_key = os.getenv("WECHAT_APIV3_KEY", "").strip()
        self.priv_path = os.getenv("WECHAT_PRIVATE_KEY_PATH", "").strip()
        self.pub_path = os.getenv("WECHAT_PLATFORM_PUBLIC_KEY_PATH", "").strip()

    def is_ready(self) -> bool:
        return (
            os.getenv("WECHAT_ENABLED", "false").lower() == "true"
            and bool(self.appid and self.mchid and self.serial_no and len(self.apiv3_key) == 32 and self.priv_path)
        )

    def _sign(self, method: str, canonical_url: str, timestamp: str, nonce: str, body: str) -> str:
        message = f"{method}\n{canonical_url}\n{timestamp}\n{nonce}\n{body}\n".encode("utf-8")
        private_key = serialization.load_pem_private_key(_load_pem_text(self.priv_path), password=None)
        sig = private_key.sign(message, padding.PKCS1v15(), hashes.SHA256())
        return base64.b64encode(sig).decode("ascii")

    def _auth_header(self, method: str, canonical_url: str, body: str = "") -> str:
        ts = str(int(time.time()))
        nonce = secrets.token_hex(16)
        sig = self._sign(method, canonical_url, ts, nonce, body)
        return (
            f'WECHATPAY2-SHA256-RSA2048 mchid="{self.mchid}",nonce_str="{nonce}",'
            f'signature="{sig}",timestamp="{ts}",serial_no="{self.serial_no}"'
        )

    async def create_native_order(
        self,
        order_no: str,
        total_fen: int,
        description: str,
        notify_url: str,
    ) -> str:
        path = "/v3/pay/transactions/native"
        payload = {
            "appid": self.appid,
            "mchid": self.mchid,
            "description": description,
            "out_trade_no": order_no,
            "notify_url": notify_url,
            "amount": {"total": total_fen, "currency": "CNY"},
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        headers = {
            "Authorization": self._auth_header("POST", path, body),
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "ZhunyouForumPay/1.0",
        }
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(self.API_BASE + path, content=body.encode("utf-8"), headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"WeChat Pay order failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        code_url = data.get("code_url")
        if not code_url:
            raise RuntimeError(f"WeChat Pay missing code_url: {data}")
        return code_url

    def is_h5_ready(self) -> bool:
        return self.is_ready() and os.getenv("WECHAT_H5_ENABLED", "false").lower() == "true"

    async def create_h5_order(
        self,
        order_no: str,
        total_fen: int,
        description: str,
        notify_url: str,
        payer_client_ip: str,
        wap_url: str,
        wap_name: str = "自由与美·科研朋友圈",
    ) -> str:
        """Official WeChat Pay v3 H5 payment (launches WeChat app from mobile browser)."""
        path = "/v3/pay/transactions/h5"
        payload = {
            "appid": self.appid,
            "mchid": self.mchid,
            "description": description,
            "out_trade_no": order_no,
            "notify_url": notify_url,
            "amount": {"total": total_fen, "currency": "CNY"},
            "scene_info": {
                "payer_client_ip": payer_client_ip or "127.0.0.1",
                "h5_info": {
                    "type": "Wap",
                    "app_name": wap_name,
                    "app_url": wap_url,
                },
            },
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        headers = {
            "Authorization": self._auth_header("POST", path, body),
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "ZhunyouForumPay/1.0",
        }
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(self.API_BASE + path, content=body.encode("utf-8"), headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"WeChat H5 Pay failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        h5_url = data.get("h5_url")
        if not h5_url:
            raise RuntimeError(f"WeChat H5 Pay missing h5_url: {data}")
        return h5_url

    async def create_jsapi_order(
        self,
        order_no: str,
        total_fen: int,
        description: str,
        notify_url: str,
        openid: str,
    ) -> str:
        """Official WeChat Pay v3 JSAPI order creation for Mini Program 1-tap payment."""
        path = "/v3/pay/transactions/jsapi"
        payload = {
            "appid": self.appid,
            "mchid": self.mchid,
            "description": description,
            "out_trade_no": order_no,
            "notify_url": notify_url,
            "amount": {"total": total_fen, "currency": "CNY"},
            "payer": {"openid": openid},
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        headers = {
            "Authorization": self._auth_header("POST", path, body),
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "ZhunyouForumPay/1.0",
        }
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(self.API_BASE + path, content=body.encode("utf-8"), headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"WeChat JSAPI Pay failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        prepay_id = data.get("prepay_id")
        if not prepay_id:
            raise RuntimeError(f"WeChat JSAPI Pay missing prepay_id: {data}")
        return prepay_id

    def build_jsapi_pay_params(self, prepay_id: str) -> Dict[str, str]:
        """Sign wx.requestPayment parameters using merchant RSA-SHA256 private key."""
        ts = str(int(time.time()))
        nonce = secrets.token_hex(16)
        pkg = f"prepay_id={prepay_id}"
        message = f"{self.appid}\n{ts}\n{nonce}\n{pkg}\n".encode("utf-8")
        private_key = serialization.load_pem_private_key(_load_pem_text(self.priv_path), password=None)
        sig = private_key.sign(message, padding.PKCS1v15(), hashes.SHA256())
        return {
            "timeStamp": ts,
            "nonceStr": nonce,
            "package": pkg,
            "signType": "RSA",
            "paySign": base64.b64encode(sig).decode("ascii"),
        }

    async def query_order(self, order_no: str) -> Dict[str, Any]:
        """Active order status fallback query so user always gets instant confirmation."""
        path = f"/v3/pay/transactions/out-trade-no/{order_no}?mchid={self.mchid}"
        headers = {
            "Authorization": self._auth_header("GET", path, ""),
            "Accept": "application/json",
            "User-Agent": "ZhunyouForumPay/1.0",
        }
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(self.API_BASE + path, headers=headers)
        if resp.status_code != 200:
            return {}
        return resp.json()

    def verify_and_decrypt_notify(self, headers: Dict[str, str], raw_body: bytes) -> Dict[str, Any]:
        # 1. Verify RSA-SHA256 signature (auto-supports both PEM public key & X.509 certificate)
        ts = headers.get("wechatpay-timestamp", "")
        nonce = headers.get("wechatpay-nonce", "")
        sig_b64 = headers.get("wechatpay-signature", "")
        pub_file = Path(self.pub_path)
        if not pub_file.is_absolute():
            pub_file = Path(__file__).resolve().parent / pub_file
        if self.pub_path and pub_file.exists():
            pem_bytes = pub_file.read_bytes()
            if b"BEGIN CERTIFICATE" in pem_bytes:
                pub_key = x509.load_pem_x509_certificate(pem_bytes).public_key()
            else:
                pub_key = serialization.load_pem_public_key(pem_bytes)
            msg = f"{ts}\n{nonce}\n".encode("utf-8") + raw_body + b"\n"
            pub_key.verify(base64.b64decode(sig_b64), msg, padding.PKCS1v15(), hashes.SHA256())

        # 2. Decrypt AEAD_AES_256_GCM resource payload
        body_json = json.loads(raw_body.decode("utf-8"))
        res = body_json["resource"]
        aesgcm = AESGCM(self.apiv3_key.encode("utf-8"))
        plaintext = aesgcm.decrypt(
            res["nonce"].encode("utf-8"),
            base64.b64decode(res["ciphertext"]),
            res.get("associated_data", "").encode("utf-8") or None,
        )
        return json.loads(plaintext.decode("utf-8"))


class AlipayF2F:
    """Alipay Enterprise Face-to-Face Precreate (alipay.trade.precreate, RSA2)."""

    GATEWAY = "https://openapi.alipay.com/gateway.do"

    def __init__(self) -> None:
        self.appid = os.getenv("ALIPAY_APPID", "").strip()
        self.priv_path = os.getenv("ALIPAY_PRIVATE_KEY_PATH", "").strip()
        self.pub_path = os.getenv("ALIPAY_PUBLIC_KEY_PATH", "").strip()

    def is_ready(self) -> bool:
        return (
            os.getenv("ALIPAY_ENABLED", "false").lower() == "true"
            and bool(self.appid and self.priv_path and self.pub_path)
        )

    def _sign_params(self, params: Dict[str, str]) -> str:
        unsigned = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] != "" and k != "sign")
        private_key = serialization.load_pem_private_key(_load_pem_text(self.priv_path), password=None)
        sig = private_key.sign(unsigned.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        return base64.b64encode(sig).decode("ascii")

    def verify_notify(self, form_data: Dict[str, str]) -> bool:
        sig_b64 = form_data.get("sign", "")
        if not sig_b64:
            return False
        unsigned = "&".join(
            f"{k}={form_data[k]}"
            for k in sorted(form_data)
            if k not in ("sign", "sign_type") and form_data[k] != ""
        )
        pub_key = serialization.load_pem_public_key(_load_pem_text(self.pub_path))
        try:
            pub_key.verify(base64.b64decode(sig_b64), unsigned.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
            return True
        except Exception:
            return False

    async def create_f2f_order(
        self,
        order_no: str,
        total_yuan: float,
        subject: str,
        notify_url: str,
    ) -> str:
        biz = {
            "out_trade_no": order_no,
            "total_amount": f"{total_yuan:.2f}",
            "subject": subject,
            "timeout_express": "15m",
        }
        params = {
            "app_id": self.appid,
            "method": "alipay.trade.precreate",
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "version": "1.0",
            "notify_url": notify_url,
            "biz_content": json.dumps(biz, ensure_ascii=False, separators=(",", ":")),
        }
        params["sign"] = self._sign_params(params)
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(self.GATEWAY, data=params)
        data = resp.json().get("alipay_trade_precreate_response", {})
        if data.get("code") != "10000" or not data.get("qr_code"):
            raise RuntimeError(f"Alipay precreate failed: {data}")
        return data["qr_code"]


async def create_dynamic_payment_qr(
    channel: str,
    order_no: str,
    total_yuan: int,
    description: str,
    public_base_url: str,
    mock_pay: bool,
    override_fen: int | None = None,
) -> Tuple[str, str, str]:
    """
    Returns (code_url, qr_data_uri, mode_label).
    """
    if mock_pay:
        code_url = f"{public_base_url.rstrip('/')}/?mock_order={order_no}&channel={channel}&amount={total_yuan}"
        return code_url, make_qr_data_uri(code_url), "mock"

    if channel == "wechat":
        wx = WeChatNativeV3()
        if not wx.is_ready():
            raise RuntimeError("微信支付商户号尚未完成配置，请联系管理员在 .env 中填入商户参数。")
        notify_url = f"{public_base_url.rstrip('/')}/api/pay/wechat/notify"
        fen = override_fen if override_fen is not None else total_yuan * 100
        code_url = await wx.create_native_order(order_no, fen, description, notify_url)
        return code_url, make_qr_data_uri(code_url), "wechat"

    if channel == "alipay":
        ali = AlipayF2F()
        if not ali.is_ready():
            raise RuntimeError("支付宝当面付尚未完成配置，请联系管理员在 .env 中填入商户参数。")
        notify_url = f"{public_base_url.rstrip('/')}/api/pay/alipay/notify"
        yuan = (override_fen / 100.0) if override_fen is not None else float(total_yuan)
        code_url = await ali.create_f2f_order(order_no, yuan, description, notify_url)
        return code_url, make_qr_data_uri(code_url), "alipay"

    raise ValueError(f"Unsupported payment channel: {channel}")

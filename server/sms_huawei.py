# -*- coding: utf-8 -*-
"""
Huawei Cloud Message & SMS (华为云消息&短信) async sender for 自由与美·科研朋友圈.
Zero external SDK required — uses official X-WSSE (SHA256 hex -> Base64) + httpx.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Tuple

import httpx


class HuaweiCloudSMS:
    """Official Huawei Cloud SMS /sms/batchSendSms/v1 client."""

    def __init__(self) -> None:
        self.enabled = os.getenv("HUAWEI_SMS_ENABLED", "false").lower() == "true"
        self.url = os.getenv(
            "HUAWEI_SMS_URL",
            "https://smsapi.cn-north-4.myhuaweicloud.com:443/sms/batchSendSms/v1",
        ).strip()
        self.app_key = os.getenv("HUAWEI_SMS_APP_KEY", "").strip()
        self.app_secret = os.getenv("HUAWEI_SMS_APP_SECRET", "").strip()
        self.sender = os.getenv("HUAWEI_SMS_SENDER", "").strip()
        self.template_id = os.getenv("HUAWEI_SMS_TEMPLATE_ID", "").strip()
        self.signature = os.getenv("HUAWEI_SMS_SIGNATURE", "").strip()

    def is_ready(self) -> bool:
        return (
            self.enabled
            and bool(self.url and self.app_key and self.app_secret and self.sender and self.template_id)
        )

    @staticmethod
    def build_wsse_header(app_key: str, app_secret: str) -> str:
        created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        nonce = uuid.uuid4().hex
        digest_hex = hashlib.sha256((nonce + created + app_secret).encode("utf-8")).hexdigest()
        digest_b64 = base64.b64encode(digest_hex.encode("utf-8")).decode("ascii")
        return (
            f'UsernameToken Username="{app_key}",PasswordDigest="{digest_b64}",'
            f'Nonce="{nonce}",Created="{created}"'
        )

    @staticmethod
    def format_phone(phone: str) -> str:
        clean = re.sub(r"[\s\-]", "", str(phone or ""))
        if clean.startswith("+86"):
            return clean
        if clean.startswith("86") and len(clean) == 13:
            return "+" + clean
        return "+86" + clean

    async def send_confirmation(self, phone: str, name: str, ticket_code: str) -> Tuple[bool, str]:
        """Send 1 registration confirmation SMS. Never raises unhandled exceptions."""
        if not self.is_ready():
            return False, "华为云短信未启用或参数未配置完整"

        receiver = self.format_phone(phone)
        safe_name = (name or "同学").strip()[:12]
        safe_code = (ticket_code or "").strip()[:16]
        form_data = {
            "from": self.sender,
            "to": receiver,
            "templateId": self.template_id,
            "templateParas": json.dumps([safe_name, safe_code], ensure_ascii=False),
            "statusCallback": "",
        }
        if self.signature:
            form_data["signature"] = self.signature

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": 'WSSE realm="SDP",profile="UsernameToken",type="Appkey"',
            "X-WSSE": self.build_wsse_header(self.app_key, self.app_secret),
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(self.url, data=form_data, headers=headers)
            data = resp.json() if resp.content else {}
            code = str(data.get("code", ""))
            if resp.status_code == 200 and code == "000000":
                return True, "000000"
            return False, f"HTTP {resp.status_code} code={code} desc={data.get('description', resp.text[:120])}"
        except Exception as exc:
            return False, f"请求异常: {str(exc)[:120]}"

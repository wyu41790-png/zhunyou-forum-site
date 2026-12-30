# -*- coding: utf-8 -*-
"""
Alibaba Cloud SMS (阿里云短信 SendSms 2017-05-25) async sender for 自由与美·科研朋友圈.
Zero external SDK required — pure stdlib HMAC-SHA1 signature + httpx.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Dict, Tuple

import httpx


class AliyunSMS:
    """Official Alibaba Cloud Dysmsapi SendSms client."""

    ENDPOINT = "https://dysmsapi.aliyuncs.com/"

    def __init__(self) -> None:
        self.enabled = os.getenv("ALIYUN_SMS_ENABLED", "false").lower() == "true"
        self.access_key_id = os.getenv("ALIYUN_SMS_ACCESS_KEY_ID", "").strip()
        self.access_key_secret = os.getenv("ALIYUN_SMS_ACCESS_KEY_SECRET", "").strip()
        self.sign_name = os.getenv("ALIYUN_SMS_SIGN_NAME", "北京准有科技有限公司").strip()
        self.template_code = os.getenv("ALIYUN_SMS_TEMPLATE_CODE", "").strip()

    def is_ready(self) -> bool:
        return (
            self.enabled
            and bool(self.access_key_id and self.access_key_secret and self.sign_name and self.template_code)
        )

    @staticmethod
    def _percent_encode(val: str) -> str:
        return urllib.parse.quote(str(val), safe="-_.~")

    @staticmethod
    def _clean_cn_phone(phone: str) -> str:
        s = re.sub(r"[\s\-]", "", str(phone or ""))
        if s.startswith("+86"):
            s = s[3:]
        elif s.startswith("86") and len(s) == 13:
            s = s[2:]
        return s

    def build_signed_params(self, phone: str, name: str, ticket_code: str) -> Dict[str, str]:
        safe_name = (name or "同学").strip()[:12]
        safe_code = (ticket_code or "").strip()[:16]
        params: Dict[str, str] = {
            "Action": "SendSms",
            "Version": "2017-05-25",
            "Format": "JSON",
            "RegionId": "cn-hangzhou",
            "AccessKeyId": self.access_key_id,
            "SignatureMethod": "HMAC-SHA1",
            "SignatureVersion": "1.0",
            "SignatureNonce": uuid.uuid4().hex,
            "Timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "PhoneNumbers": self._clean_cn_phone(phone),
            "SignName": self.sign_name,
            "TemplateCode": self.template_code,
            "TemplateParam": json.dumps({"name": safe_name, "code": safe_code}, ensure_ascii=False, separators=(",", ":")),
        }
        canonical = "&".join(
            f"{self._percent_encode(k)}={self._percent_encode(params[k])}"
            for k in sorted(params.keys())
        )
        string_to_sign = f"POST&%2F&{self._percent_encode(canonical)}"
        digest = hmac.new(
            (self.access_key_secret + "&").encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha1,
        ).digest()
        params["Signature"] = base64.b64encode(digest).decode("ascii")
        return params

    async def send_confirmation(self, phone: str, name: str, ticket_code: str) -> Tuple[bool, str]:
        if not self.is_ready():
            return False, "阿里云短信未启用或参数未配置完整"
        signed = self.build_signed_params(phone, name, ticket_code)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(self.ENDPOINT, data=signed)
            data = resp.json() if resp.content else {}
            code = str(data.get("Code", ""))
            if resp.status_code == 200 and code == "OK":
                return True, "OK"
            return False, f"HTTP {resp.status_code} Code={code} Msg={data.get('Message', resp.text[:120])}"
        except Exception as exc:
            return False, f"请求异常: {str(exc)[:120]}"

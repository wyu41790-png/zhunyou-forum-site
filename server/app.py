# -*- coding: utf-8 -*-
"""
自由与美·科研朋友圈 (2027.01.16—17 · 北京) — 报名登记与动态扫码支付后端
运行：uvicorn app:app --host 0.0.0.0 --port 8088
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Literal, Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from email_notify import ForumEmailSender
from pay_providers import (
    AlipayF2F,
    WeChatMiniProgram,
    WeChatNativeV3,
    create_dynamic_payment_qr,
    make_qr_data_uri,
)
from sms_aliyun import AliyunSMS
from sms_huawei import HuaweiCloudSMS

SERVER_DIR = Path(__file__).resolve().parent
SITE_DIR = SERVER_DIR.parent
load_dotenv(SERVER_DIR / ".env")

MOCK_PAY = os.getenv("MOCK_PAY", "true").lower() == "true"
TEST_1_FEN = os.getenv("TEST_1_FEN", "false").lower() == "true"
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://forum.werdenai.com").rstrip("/")
MAX_SEATS = int(os.getenv("MAX_SEATS", "80"))
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "zhunyou-admin-2027")
FEISHU_WEBHOOK_URL = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
FEISHU_BITABLE_WEBHOOK_URL = os.getenv("FEISHU_BITABLE_WEBHOOK_URL", "").strip()

DB_PATH_RAW = Path(os.getenv("DB_PATH", "./data/orders.db"))
DB_PATH = DB_PATH_RAW if DB_PATH_RAW.is_absolute() else (SERVER_DIR / DB_PATH_RAW)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# Official tier unit prices (CNY per person, max 5 people per group order)
TIER_UNIT_PRICE: Dict[int, int] = {
    1: 600,
    2: 550,
    3: 500,
    4: 450,
    5: 430,
}

app = FastAPI(title="自由与美·科研朋友圈 报名与支付接口", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@contextmanager
def db_conn():
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_no TEXT UNIQUE NOT NULL,
                ticket_code TEXT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                wechat TEXT NOT NULL,
                affiliation TEXT NOT NULL,
                people_count INTEGER NOT NULL,
                unit_price INTEGER NOT NULL,
                total_amount INTEGER NOT NULL,
                channel TEXT NOT NULL,
                pay_mode TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                need_invoice INTEGER NOT NULL DEFAULT 0,
                invoice_title TEXT DEFAULT '',
                invoice_tax_id TEXT DEFAULT '',
                invoice_email TEXT DEFAULT '',
                question_note TEXT DEFAULT '',
                companions_note TEXT DEFAULT '',
                code_url TEXT DEFAULT '',
                provider_trade_no TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                paid_at TEXT DEFAULT '',
                group_added INTEGER NOT NULL DEFAULT 0,
                invoiced INTEGER NOT NULL DEFAULT 0,
                admin_note TEXT DEFAULT '',
                jsapi_out_trade_no TEXT DEFAULT '',
                sms_sent TEXT DEFAULT '',
                email TEXT DEFAULT '',
                email_sent TEXT DEFAULT ''
            )
            """
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
        if "group_added" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN group_added INTEGER NOT NULL DEFAULT 0")
        if "invoiced" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN invoiced INTEGER NOT NULL DEFAULT 0")
        if "admin_note" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN admin_note TEXT DEFAULT ''")
        if "jsapi_out_trade_no" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN jsapi_out_trade_no TEXT DEFAULT ''")
        if "sms_sent" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN sms_sent TEXT DEFAULT ''")
        if "email" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN email TEXT DEFAULT ''")
        if "email_sent" not in cols:
            conn.execute("ALTER TABLE orders ADD COLUMN email_sent TEXT DEFAULT ''")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS speaker_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_no TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                contact TEXT NOT NULL,
                stage_field TEXT NOT NULL,
                reg_status TEXT NOT NULL,
                slot_type TEXT NOT NULL,
                track TEXT DEFAULT '',
                topic_title TEXT NOT NULL,
                outline TEXT NOT NULL,
                extra_note TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'NEW',
                admin_note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )


init_db()


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def expire_stale_orders(conn: sqlite3.Connection) -> None:
    conn.execute(
        "UPDATE orders SET status='EXPIRED' WHERE status='PENDING' AND expires_at < ?",
        (now_iso(),),
    )


def get_seat_stats(conn: sqlite3.Connection) -> Dict[str, int]:
    expire_stale_orders(conn)
    row_paid = conn.execute(
        "SELECT COALESCE(SUM(people_count), 0) AS s FROM orders WHERE status='PAID'"
    ).fetchone()
    row_pending = conn.execute(
        "SELECT COALESCE(SUM(people_count), 0) AS s FROM orders WHERE status='PENDING'"
    ).fetchone()
    paid = int(row_paid["s"])
    pending = int(row_pending["s"])
    remaining = max(0, MAX_SEATS - paid - pending)
    return {
        "max_seats": MAX_SEATS,
        "paid_seats": paid,
        "pending_seats": pending,
        "remaining_seats": remaining,
        "unlimited": True,
    }


def make_order_no() -> str:
    ts = datetime.now().strftime("%y%m%d%H%M")
    rand = f"{secrets.randbelow(9000) + 1000}"
    return f"ZY{ts}{rand}"


def make_ticket_code() -> str:
    return f"KF-{secrets.token_hex(3).upper()}"


def make_submission_no() -> str:
    ts = datetime.now().strftime("%y%m%d")
    rand = secrets.token_hex(2).upper()
    return f"SPK-{ts}-{rand}"


async def notify_feishu_speaker(sub: sqlite3.Row) -> None:
    if not FEISHU_WEBHOOK_URL:
        return
    outline_preview = (sub["outline"] or "").strip()
    if len(outline_preview) > 240:
        outline_preview = outline_preview[:240] + "…"
    track_line = f"意向赛道：{sub['track']}\n" if (sub["track"] or "").strip() else ""
    extra_line = f"补充链接：{sub['extra_note']}\n" if (sub["extra_note"] or "").strip() else ""
    text = (
        f"【科研朋友圈·新青年讲者投稿】\n"
        f"回执编号：{sub['submission_no']}\n"
        f"分享人：{sub['name']}｜{sub['stage_field']}\n"
        f"联系方式：{sub['contact']}\n"
        f"报名状态：{sub['reg_status']}\n"
        f"意向形式：{sub['slot_type']}\n"
        f"{track_line}"
        f"拟定主题：{sub['topic_title']}\n"
        f"核心提纲：{outline_preview}\n"
        f"{extra_line}"
        f"后台管理：{PUBLIC_BASE_URL}/admin.html"
    )
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            await client.post(FEISHU_WEBHOOK_URL, json={"msg_type": "text", "content": {"text": text}})
    except Exception:
        pass


async def send_order_confirmation_email(order: sqlite3.Row, override_email: str = "") -> str:
    """Send official HTML confirmation email to main registrant (+ any companion with email)."""
    mailer = ForumEmailSender()
    if not mailer.is_ready():
        return ""

    comp_list = []
    try:
        comp_list = json.loads(order["companions_note"]) if order["companions_note"] else []
        if not isinstance(comp_list, list):
            comp_list = []
    except Exception:
        comp_list = []

    attendee_names = [order["name"]] + [c.get("name", "") for c in comp_list if c.get("name")]
    targets = []
    seen = set()

    def _add_target(addr: str, person_name: str) -> None:
        a = (addr or "").strip()
        if a and "@" in a and a.lower() not in seen:
            seen.add(a.lower())
            targets.append((a, person_name or order["name"]))

    if override_email.strip():
        _add_target(override_email.strip(), order["name"])
    else:
        _add_target(order["email"] or order["invoice_email"] or "", order["name"])
        for c in comp_list:
            _add_target(c.get("email", ""), c.get("name", "同学"))

    if not targets:
        return "未填写邮箱"

    ok_count = 0
    errors: List[str] = []
    for addr, pname in targets:
        ok, detail = await mailer.send_confirmation(
            to_email=addr,
            recipient_name=pname,
            order_no=order["order_no"],
            ticket_code=order["ticket_code"] or "",
            people_count=int(order["people_count"] or 1),
            total_amount=int(order["total_amount"] or 0),
            paid_at=order["paid_at"] or now_iso(),
            attendee_names=attendee_names,
        )
        if ok:
            ok_count += 1
        else:
            errors.append(f"{addr}:{detail}")

    summary = f"已发 {ok_count}/{len(targets)} 封"
    if errors:
        summary += " (" + "; ".join(errors)[:120] + ")"
    with db_conn() as conn:
        if override_email.strip() and not (order["email"] or "").strip():
            conn.execute(
                "UPDATE orders SET email=?, email_sent=? WHERE id=?",
                (override_email.strip(), summary, order["id"]),
            )
        else:
            conn.execute("UPDATE orders SET email_sent=? WHERE id=?", (summary, order["id"]))
    return summary


async def send_order_confirmation_sms(order: sqlite3.Row) -> str:
    """Send confirmation SMS (prefers Aliyun SMS if enabled, falls back to Huawei Cloud SMS)."""
    ali = AliyunSMS()
    hw = HuaweiCloudSMS()
    sms = ali if ali.is_ready() else (hw if hw.is_ready() else None)
    if sms is None:
        return ""
    recipients = [(order["phone"], order["name"])]
    try:
        comp_list = json.loads(order["companions_note"]) if order["companions_note"] else []
        if isinstance(comp_list, list):
            for c in comp_list:
                if c.get("phone"):
                    recipients.append((c["phone"], c.get("name", "同学")))
    except Exception:
        pass

    ok_count = 0
    errors: List[str] = []
    ticket_code = order["ticket_code"] or ""
    for phone, name in recipients:
        ok, detail = await sms.send_confirmation(phone, name, ticket_code)
        if ok:
            ok_count += 1
        else:
            errors.append(f"{name}:{detail}")

    summary = f"已发 {ok_count}/{len(recipients)} 条"
    if errors:
        summary += " (" + "; ".join(errors)[:120] + ")"
    with db_conn() as conn:
        conn.execute("UPDATE orders SET sms_sent=? WHERE id=?", (summary, order["id"]))
    return summary


async def notify_feishu(order: sqlite3.Row) -> None:
    try:
        comp_list = json.loads(order["companions_note"]) if order["companions_note"] else []
        if not isinstance(comp_list, list):
            comp_list = []
    except Exception:
        comp_list = []

    inv_str = (
        f"抬头：{order['invoice_title']}｜税号：{order['invoice_tax_id']}｜邮箱：{order['invoice_email']}"
        if order["need_invoice"]
        else "暂不需要"
    )

    # 1. Optional Feishu group bot broadcast
    if FEISHU_WEBHOOK_URL:
        comp_lines = ""
        if comp_list:
            comp_lines = "\n同行伙伴：\n" + "\n".join(
                f"  - {c.get('name','')}｜{c.get('phone','')}｜微信:{c.get('wechat','')}｜{c.get('affiliation','')}"
                for c in comp_list
            )
        text = (
            f"【科研朋友圈·新报名到账】\n"
            f"订单号：{order['order_no']}（凭证 {order['ticket_code']}）\n"
            f"主报名人：{order['name']}｜手机：{order['phone']}｜微信：{order['wechat']}\n"
            f"院校专业：{order['affiliation']}\n"
            f"人数金额：{order['people_count']} 人同行 · ¥{order['total_amount']}（{order['channel']}）{comp_lines}\n"
            f"发票：{inv_str}\n"
            f"关注问题：{order['question_note'] or '未填写'}"
        )
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                await client.post(FEISHU_WEBHOOK_URL, json={"msg_type": "text", "content": {"text": text}})
        except Exception:
            pass

    # 2. Optional Feishu Bitable Webhook automation (1 row per attendee: registrant + each companion)
    if FEISHU_BITABLE_WEBHOOK_URL:
        rows_to_push = [
            {
                "order_no": order["order_no"],
                "ticket_code": order["ticket_code"] or "",
                "role": "主报名人",
                "name": order["name"],
                "phone": order["phone"],
                "wechat": order["wechat"],
                "affiliation": order["affiliation"],
                "people_count": str(order["people_count"]),
                "total_amount": str(order["total_amount"]),
                "need_invoice": "是" if order["need_invoice"] else "否",
                "invoice_info": inv_str,
                "question_note": order["question_note"] or "",
                "paid_at": order["paid_at"] or "",
            }
        ]
        for idx, c in enumerate(comp_list, start=1):
            rows_to_push.append(
                {
                    "order_no": order["order_no"],
                    "ticket_code": order["ticket_code"] or "",
                    "role": f"同行伙伴{idx}",
                    "name": c.get("name", ""),
                    "phone": c.get("phone", ""),
                    "wechat": c.get("wechat", ""),
                    "affiliation": c.get("affiliation", ""),
                    "people_count": str(order["people_count"]),
                    "total_amount": "0（已含在主报名人订单）",
                    "need_invoice": "随主单",
                    "invoice_info": "",
                    "question_note": "",
                    "paid_at": order["paid_at"] or "",
                }
            )
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                for payload in rows_to_push:
                    await client.post(FEISHU_BITABLE_WEBHOOK_URL, json=payload)
        except Exception:
            pass


def _clean_cn_phone(v: str) -> str:
    clean = re.sub(r"[\s\-]", "", v)
    if clean.startswith("+86"):
        clean = clean[3:]
    elif clean.startswith("86") and len(clean) == 13:
        clean = clean[2:]
    if not re.match(r"^1[3-9]\d{9}$", clean):
        raise ValueError("请输入正确的 11 位中国大陆手机号")
    return clean


def _clean_email(v: str) -> str:
    clean = str(v or "").strip()
    if not clean:
        return ""
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", clean):
        raise ValueError("请输入正确的邮箱地址")
    return clean


class CompanionInfo(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    phone: str = Field(..., min_length=6, max_length=20)
    wechat: str = Field(..., min_length=2, max_length=50)
    affiliation: str = Field(..., min_length=2, max_length=100)
    email: str = Field("", max_length=100)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: str) -> str:
        return _clean_cn_phone(v)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return _clean_email(v)


class CreateOrderReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    phone: str = Field(..., min_length=6, max_length=20)
    wechat: str = Field(..., min_length=2, max_length=50)
    email: str = Field("", max_length=100)
    affiliation: str = Field(..., min_length=2, max_length=100)
    people_count: int = Field(..., ge=1, le=5)
    companions: List[CompanionInfo] = Field(default_factory=list)
    channel: Literal["wechat", "alipay"] = "wechat"
    need_invoice: bool = False
    invoice_title: str = Field("", max_length=100)
    invoice_tax_id: str = Field("", max_length=40)
    invoice_email: str = Field("", max_length=80)
    question_note: str = Field("", max_length=400)
    companions_note: str = Field("", max_length=500)
    prefer_h5: bool = False
    pay_scene: Literal["native", "h5", "jsapi"] = "native"

    @field_validator("phone")
    @classmethod
    def check_phone(cls, v: str) -> str:
        return _clean_cn_phone(v)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return _clean_email(v)


class ResendEmailReq(BaseModel):
    email: str = Field("", max_length=100)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return _clean_email(v)


class JsapiPayReq(BaseModel):
    code: str = Field(..., min_length=4, max_length=128)


class AdminOrderFlagsReq(BaseModel):
    group_added: Optional[bool] = None
    invoiced: Optional[bool] = None
    admin_note: Optional[str] = Field(default=None, max_length=200)


class SpeakerSubmissionReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    contact: str = Field(..., min_length=2, max_length=60)
    stage_field: str = Field(..., min_length=2, max_length=100)
    reg_status: str = Field(..., min_length=2, max_length=60)
    slot_type: str = Field(..., min_length=2, max_length=80)
    track: str = Field("", max_length=80)
    topic_title: str = Field(..., min_length=2, max_length=140)
    outline: str = Field(..., min_length=15, max_length=2000)
    extra_note: str = Field("", max_length=400)


class AdminSpeakerStatusReq(BaseModel):
    status: Optional[Literal["NEW", "CONTACTED", "CONFIRMED", "ARCHIVED"]] = None
    admin_note: Optional[str] = Field(default=None, max_length=300)


@app.get("/api/health")
def api_health():
    wx = WeChatNativeV3()
    mp = WeChatMiniProgram()
    wx_ready = wx.is_ready()
    ali_ready = AlipayF2F().is_ready()
    channels: List[str] = []
    if MOCK_PAY:
        channels = ["wechat", "alipay"]
    else:
        if wx_ready:
            channels.append("wechat")
        if ali_ready:
            channels.append("alipay")
    with db_conn() as conn:
        stats = get_seat_stats(conn)
    return {
        "ok": True,
        "mock_pay": MOCK_PAY,
        "channels": channels,
        "wechat_h5_enabled": (not MOCK_PAY) and wx.is_h5_ready(),
        "wechat_mp_enabled": wx_ready and mp.is_jump_enabled(),
        "aliyun_sms_enabled": AliyunSMS().is_ready(),
        "huawei_sms_enabled": HuaweiCloudSMS().is_ready(),
        "email_notify_enabled": ForumEmailSender().is_ready(),
        "quota": stats,
    }


@app.get("/api/quota")
def api_quota():
    with db_conn() as conn:
        return get_seat_stats(conn)


@app.post("/api/orders")
async def api_create_order(req: CreateOrderReq, request: Request):
    expected_companions = req.people_count - 1
    if len(req.companions) != expected_companions:
        raise HTTPException(
            status_code=422,
            detail=f"您选择了 {req.people_count} 人同行，请完整填写其余 {expected_companions} 位同行伙伴的姓名、手机号、微信号与院校专业。",
        )

    unit_price = TIER_UNIT_PRICE[req.people_count]
    total_amount = unit_price * req.people_count
    order_no = make_order_no()
    created_at = now_iso()
    expires_at = (datetime.now() + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    companions_serialized = json.dumps(
        [
            {
                "name": c.name.strip(),
                "phone": c.phone,
                "wechat": c.wechat.strip(),
                "affiliation": c.affiliation.strip(),
                "email": c.email.strip(),
            }
            for c in req.companions
        ],
        ensure_ascii=False,
    )

    with db_conn() as conn:
        expire_stale_orders(conn)

    desc = f"自由与美科研朋友圈论坛({req.people_count}人同行)"
    charge_fen = 1 if (TEST_1_FEN and not MOCK_PAY) else total_amount * 100
    h5_url = ""
    code_url = ""
    qr_data_uri = ""
    pay_mode = "mock"

    try:
        wx = WeChatNativeV3()
        if req.pay_scene == "jsapi":
            # Order created directly inside WeChat Mini Program; JSAPI prepay happens in /jsapi-pay
            pay_mode = "mock" if MOCK_PAY else "wechat"
        elif (req.prefer_h5 or req.pay_scene == "h5") and req.channel == "wechat" and (not MOCK_PAY) and wx.is_h5_ready():
            fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            client_ip = fwd or (request.client.host if request.client else "127.0.0.1")
            notify_url = f"{PUBLIC_BASE_URL}/api/pay/wechat/notify"
            h5_url = await wx.create_h5_order(
                order_no=order_no,
                total_fen=charge_fen,
                description=desc,
                notify_url=notify_url,
                payer_client_ip=client_ip,
                wap_url=PUBLIC_BASE_URL,
            )
            code_url = h5_url
            pay_mode = "wechat"
        else:
            code_url, qr_data_uri, pay_mode = await create_dynamic_payment_qr(
                channel=req.channel,
                order_no=order_no,
                total_yuan=total_amount,
                description=desc,
                public_base_url=PUBLIC_BASE_URL,
                mock_pay=MOCK_PAY,
                override_fen=charge_fen if (TEST_1_FEN and not MOCK_PAY) else None,
            )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    with db_conn() as conn:
        conn.execute(
            """
            INSERT INTO orders (
                order_no, name, phone, wechat, email, affiliation,
                people_count, unit_price, total_amount, channel, pay_mode,
                status, need_invoice, invoice_title, invoice_tax_id, invoice_email,
                question_note, companions_note, code_url, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_no,
                req.name.strip(),
                req.phone,
                req.wechat.strip(),
                req.email.strip(),
                req.affiliation.strip(),
                req.people_count,
                unit_price,
                total_amount,
                req.channel,
                pay_mode,
                1 if req.need_invoice else 0,
                req.invoice_title.strip(),
                req.invoice_tax_id.strip(),
                req.invoice_email.strip() or req.email.strip(),
                req.question_note.strip(),
                companions_serialized,
                code_url,
                created_at,
                expires_at,
            ),
        )

    return {
        "order_no": order_no,
        "people_count": req.people_count,
        "unit_price": unit_price,
        "total_amount": total_amount,
        "channel": req.channel,
        "pay_mode": pay_mode,
        "mock_pay": MOCK_PAY,
        "qr_data_uri": qr_data_uri,
        "h5_url": h5_url,
        "expires_at": expires_at,
        "expires_in_sec": 900,
    }


async def _active_check_wechat_paid(row: sqlite3.Row) -> sqlite3.Row:
    """Query both Native/H5 out_trade_no and Mini Program JSAPI trade_no so confirmation is instant."""
    if row["status"] != "PENDING" or row["pay_mode"] != "wechat" or MOCK_PAY:
        return row
    wx = WeChatNativeV3()
    if not wx.is_ready():
        return row
    candidates = [row["order_no"]]
    jsapi_no = (row["jsapi_out_trade_no"] or "").strip()
    if jsapi_no and jsapi_no not in candidates:
        candidates.append(jsapi_no)
    for trade_no in candidates:
        try:
            wx_info = await wx.query_order(trade_no)
            if wx_info.get("trade_state") == "SUCCESS":
                updated = await _mark_order_paid(row["order_no"], wx_info.get("transaction_id", ""))
                if updated:
                    return updated
        except Exception:
            pass
    return row


@app.post("/api/orders/{order_no}/jsapi-pay")
async def api_order_jsapi_pay(order_no: str, req: JsapiPayReq):
    """Create a WeChat Pay v3 JSAPI prepay session for Mini Program 1-tap wx.requestPayment."""
    with db_conn() as conn:
        expire_stale_orders(conn)
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="订单不存在")
    if row["status"] == "PAID":
        return {"already_paid": True, "ticket_code": row["ticket_code"], "order_no": row["order_no"]}
    if row["status"] != "PENDING":
        raise HTTPException(status_code=410, detail="订单已超时关闭，请重新提交报名。")

    if MOCK_PAY:
        updated = await _mark_order_paid(order_no, f"MOCK-MP-{secrets.token_hex(3).upper()}")
        return {
            "already_paid": True,
            "mock_pay": True,
            "ticket_code": updated["ticket_code"] if updated else "",
            "order_no": order_no,
        }

    wx = WeChatNativeV3()
    mp = WeChatMiniProgram()
    if not wx.is_ready():
        raise HTTPException(status_code=503, detail="微信支付商户参数尚未就绪")
    try:
        openid = await mp.code2session(req.code)
        # Use distinct out_trade_no suffix if a Native QR was already created for this order (avoids WeChat collision)
        existing_jsapi = (row["jsapi_out_trade_no"] or "").strip()
        if existing_jsapi:
            jsapi_trade_no = existing_jsapi
        elif (row["code_url"] or "").strip():
            jsapi_trade_no = f"{order_no}J{secrets.randbelow(90) + 10}"
        else:
            jsapi_trade_no = order_no

        desc = f"自由与美科研朋友圈论坛({row['people_count']}人同行)"
        charge_fen = 1 if TEST_1_FEN else int(row["total_amount"]) * 100
        notify_url = f"{PUBLIC_BASE_URL}/api/pay/wechat/notify"
        prepay_id = await wx.create_jsapi_order(
            order_no=jsapi_trade_no,
            total_fen=charge_fen,
            description=desc,
            notify_url=notify_url,
            openid=openid,
        )
        pay_params = wx.build_jsapi_pay_params(prepay_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    with db_conn() as conn:
        conn.execute("UPDATE orders SET jsapi_out_trade_no=? WHERE order_no=?", (jsapi_trade_no, order_no))

    return {
        "already_paid": False,
        "order_no": order_no,
        "total_amount": row["total_amount"],
        "pay_params": pay_params,
    }


@app.post("/api/orders/{order_no}/mp-scheme")
async def api_order_mp_scheme(order_no: str):
    """Generate a weixin://dl/business/?t=... URL Scheme jumping straight to the Mini Program checkout page."""
    with db_conn() as conn:
        expire_stale_orders(conn)
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="订单不存在")
    mp = WeChatMiniProgram()
    if not mp.is_jump_enabled():
        raise HTTPException(status_code=503, detail="小程序直跳通道尚未开启")
    try:
        openlink = await mp.generate_url_scheme("pages/pay/pay", f"order={order_no}")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"openlink": openlink, "order_no": order_no}


@app.get("/api/orders/{order_no}/pay-info")
async def api_order_pay_info(order_no: str):
    """Resume an existing order across devices (e.g. phone -> PC scan or Mini Program checkout)."""
    with db_conn() as conn:
        expire_stale_orders(conn)
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="订单不存在")

    row = await _active_check_wechat_paid(row)

    rem_sec = 0
    if row["status"] == "PENDING":
        try:
            exp_dt = datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S")
            rem_sec = max(0, int((exp_dt - datetime.now()).total_seconds()))
        except Exception:
            rem_sec = 0

    code_url = row["code_url"] or ""
    is_h5 = code_url.startswith("https://wx.tenpay.com/")
    qr_data_uri = make_qr_data_uri(code_url) if (row["status"] == "PENDING" and code_url and not is_h5) else ""
    return {
        "order_no": row["order_no"],
        "status": row["status"],
        "ticket_code": row["ticket_code"] or "",
        "name": row["name"],
        "email": row["email"] or "",
        "affiliation": row["affiliation"],
        "people_count": row["people_count"],
        "total_amount": row["total_amount"],
        "channel": row["channel"],
        "pay_mode": row["pay_mode"],
        "mock_pay": MOCK_PAY,
        "qr_data_uri": qr_data_uri,
        "h5_url": code_url if (row["status"] == "PENDING" and is_h5) else "",
        "paid_at": row["paid_at"] or "",
        "expires_at": row["expires_at"],
        "expires_in_sec": rem_sec,
    }


@app.get("/api/orders/{order_no}/status")
async def api_order_status(order_no: str):
    with db_conn() as conn:
        expire_stale_orders(conn)
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="订单不存在")

    row = await _active_check_wechat_paid(row)

    return {
        "order_no": row["order_no"],
        "status": row["status"],
        "ticket_code": row["ticket_code"] or "",
        "name": row["name"],
        "email": row["email"] or "",
        "people_count": row["people_count"],
        "total_amount": row["total_amount"],
        "paid_at": row["paid_at"] or "",
        "expires_at": row["expires_at"],
    }


async def _mark_order_paid(order_no_or_jsapi: str, provider_trade_no: str) -> Optional[sqlite3.Row]:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE order_no=? OR jsapi_out_trade_no=?",
            (order_no_or_jsapi, order_no_or_jsapi),
        ).fetchone()
        if not row:
            return None
        if row["status"] == "PAID":
            return row
        ticket_code = make_ticket_code()
        paid_at = now_iso()
        conn.execute(
            "UPDATE orders SET status='PAID', ticket_code=?, provider_trade_no=?, paid_at=? WHERE id=?",
            (ticket_code, provider_trade_no, paid_at, row["id"]),
        )
        updated = conn.execute("SELECT * FROM orders WHERE id=?", (row["id"],)).fetchone()
    if updated:
        await notify_feishu(updated)
        await send_order_confirmation_email(updated)
        await send_order_confirmation_sms(updated)
    return updated


@app.post("/api/orders/{order_no}/mock-pay")
async def api_mock_pay(order_no: str):
    if not MOCK_PAY:
        raise HTTPException(status_code=403, detail="当前为正式收款模式，模拟支付已关闭")
    updated = await _mark_order_paid(order_no, f"MOCK-{secrets.token_hex(4).upper()}")
    if not updated:
        raise HTTPException(status_code=404, detail="订单不存在")
    return {
        "ok": True,
        "order_no": updated["order_no"],
        "status": updated["status"],
        "ticket_code": updated["ticket_code"],
        "paid_at": updated["paid_at"],
    }


@app.post("/api/pay/wechat/notify")
async def api_wechat_notify(request: Request):
    raw_body = await request.body()
    wx = WeChatNativeV3()
    try:
        info = wx.verify_and_decrypt_notify({k.lower(): v for k, v in request.headers.items()}, raw_body)
    except Exception as exc:
        return Response(
            content=f'{{"code":"FAIL","message":"{str(exc)[:120]}"}}',
            status_code=400,
            media_type="application/json",
        )
    if info.get("trade_state") == "SUCCESS":
        await _mark_order_paid(info["out_trade_no"], info.get("transaction_id", ""))
    return {"code": "SUCCESS", "message": "成功"}


@app.post("/api/pay/alipay/notify")
async def api_alipay_notify(request: Request):
    form = dict(await request.form())
    str_form = {str(k): str(v) for k, v in form.items()}
    ali = AlipayF2F()
    if not ali.verify_notify(str_form):
        return PlainTextResponse("failure", status_code=400)
    if str_form.get("trade_status") in ("TRADE_SUCCESS", "TRADE_FINISHED"):
        await _mark_order_paid(str_form["out_trade_no"], str_form.get("trade_no", ""))
    return PlainTextResponse("success")


def _check_admin(token_q: Optional[str], token_h: Optional[str]) -> None:
    token = token_h or token_q or ""
    if not secrets.compare_digest(token, ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="管理员口令无效")


@app.get("/api/admin/orders")
def api_admin_orders(
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    with db_conn() as conn:
        stats = get_seat_stats(conn)
        rows = conn.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
        orders_out = []
        paid_revenue = 0
        for r in rows:
            d = dict(r)
            try:
                d["companions"] = json.loads(d.get("companions_note") or "[]")
                if not isinstance(d["companions"], list):
                    d["companions"] = []
            except Exception:
                d["companions"] = []
            if d["status"] == "PAID":
                paid_revenue += int(d["total_amount"] or 0)
            orders_out.append(d)
        stats["paid_revenue"] = paid_revenue
        return {"quota": stats, "orders": orders_out}


@app.post("/api/admin/orders/{order_no}/flags")
def api_admin_update_flags(
    order_no: str,
    req: AdminOrderFlagsReq,
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    updates = []
    params = []
    if req.group_added is not None:
        updates.append("group_added=?")
        params.append(1 if req.group_added else 0)
    if req.invoiced is not None:
        updates.append("invoiced=?")
        params.append(1 if req.invoiced else 0)
    if req.admin_note is not None:
        updates.append("admin_note=?")
        params.append(req.admin_note.strip())
    if not updates:
        return {"ok": True}
    params.append(order_no)
    with db_conn() as conn:
        cur = conn.execute(f"UPDATE orders SET {', '.join(updates)} WHERE order_no=?", params)
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="订单不存在")
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    return {"ok": True, "order": dict(row)}


@app.post("/api/admin/orders/{order_no}/resend-email")
async def api_admin_resend_email(
    order_no: str,
    req: Optional[ResendEmailReq] = None,
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="订单不存在")
    if not ForumEmailSender().is_ready():
        raise HTTPException(status_code=503, detail="邮件发送服务尚未启用，请先在 .env 中配置 SMTP 参数")
    override = req.email if req else ""
    summary = await send_order_confirmation_email(row, override_email=override)
    return {"ok": True, "order_no": order_no, "email_sent": summary}


@app.post("/api/admin/orders/{order_no}/resend-sms")
async def api_admin_resend_sms(
    order_no: str,
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="订单不存在")
    if not (AliyunSMS().is_ready() or HuaweiCloudSMS().is_ready()):
        raise HTTPException(status_code=503, detail="短信服务尚未启用或 .env 参数未填全")
    summary = await send_order_confirmation_sms(row)
    return {"ok": True, "order_no": order_no, "sms_sent": summary}


@app.get("/api/admin/export.csv")
def api_admin_export_csv(
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    with db_conn() as conn:
        expire_stale_orders(conn)
        rows = conn.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for clean Excel Chinese display
    writer = csv.writer(buf)
    writer.writerow([
        "订单号", "电子凭证号", "支付状态", "参会身份", "姓名", "手机号", "微信号", "邮箱", "院校/单位与专业",
        "订单人数", "单价(元)", "订单实付总额(元)", "支付渠道", "支付模式",
        "是否已拉群", "是否已开票", "邮件通知", "内部备注",
        "是否开票", "发票抬头", "税号", "开票邮箱", "最想聊的问题",
        "下单时间", "支付时间", "商户流水号"
    ])
    for r in rows:
        writer.writerow([
            r["order_no"], r["ticket_code"] or "", r["status"], "主报名人",
            r["name"], r["phone"], r["wechat"], r["email"] or "", r["affiliation"],
            r["people_count"], r["unit_price"], r["total_amount"], r["channel"], r["pay_mode"],
            "已拉群" if r["group_added"] else "待拉群",
            "已开票" if r["invoiced"] else ("待开票" if r["need_invoice"] else "无需"),
            r["email_sent"] or "",
            r["admin_note"] or "",
            "是" if r["need_invoice"] else "否", r["invoice_title"], r["invoice_tax_id"], r["invoice_email"],
            r["question_note"], r["created_at"], r["paid_at"], r["provider_trade_no"],
        ])
        # Expand each companion into its own attendance row for effortless check-in
        try:
            comp_list = json.loads(r["companions_note"]) if r["companions_note"] else []
        except Exception:
            comp_list = []
        if isinstance(comp_list, list):
            for idx, c in enumerate(comp_list, start=1):
                writer.writerow([
                    r["order_no"], r["ticket_code"] or "", r["status"], f"同行伙伴{idx}",
                    c.get("name", ""), c.get("phone", ""), c.get("wechat", ""), c.get("email", ""), c.get("affiliation", ""),
                    r["people_count"], r["unit_price"], "", r["channel"], r["pay_mode"],
                    "随主单" if r["group_added"] else "待拉群", "", "", "",
                    "", "", "", "",
                    "", r["created_at"], r["paid_at"], r["provider_trade_no"],
                ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="zhunyou_forum_orders.csv"'},
    )


@app.post("/api/speakers")
async def api_create_speaker_submission(req: SpeakerSubmissionReq):
    submission_no = make_submission_no()
    created_at = now_iso()
    with db_conn() as conn:
        conn.execute(
            """
            INSERT INTO speaker_submissions (
                submission_no, name, contact, stage_field, reg_status,
                slot_type, track, topic_title, outline, extra_note,
                status, admin_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'NEW', '', ?)
            """,
            (
                submission_no,
                req.name.strip(),
                req.contact.strip(),
                req.stage_field.strip(),
                req.reg_status.strip(),
                req.slot_type.strip(),
                req.track.strip(),
                req.topic_title.strip(),
                req.outline.strip(),
                req.extra_note.strip(),
                created_at,
            ),
        )
        row = conn.execute(
            "SELECT * FROM speaker_submissions WHERE submission_no=?",
            (submission_no,),
        ).fetchone()
    if row:
        await notify_feishu_speaker(row)
    return {
        "ok": True,
        "submission_no": submission_no,
        "created_at": created_at,
    }


@app.get("/api/admin/speakers")
def api_admin_speakers(
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM speaker_submissions ORDER BY id DESC").fetchall()
    items = [dict(r) for r in rows]
    summary = {
        "total": len(items),
        "new_count": sum(1 for x in items if x["status"] == "NEW"),
        "contacted_count": sum(1 for x in items if x["status"] == "CONTACTED"),
        "confirmed_count": sum(1 for x in items if x["status"] == "CONFIRMED"),
        "main_slot_count": sum(1 for x in items if "主会场" in (x["slot_type"] or "")),
        "night_slot_count": sum(1 for x in items if "夜谈" in (x["slot_type"] or "")),
    }
    return {"summary": summary, "submissions": items}


@app.post("/api/admin/speakers/{submission_no}/status")
def api_admin_update_speaker(
    submission_no: str,
    req: AdminSpeakerStatusReq,
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    updates = []
    params = []
    if req.status is not None:
        updates.append("status=?")
        params.append(req.status)
    if req.admin_note is not None:
        updates.append("admin_note=?")
        params.append(req.admin_note.strip())
    if not updates:
        return {"ok": True}
    params.append(submission_no)
    with db_conn() as conn:
        cur = conn.execute(
            f"UPDATE speaker_submissions SET {', '.join(updates)} WHERE submission_no=?",
            params,
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="投稿记录不存在")
        row = conn.execute(
            "SELECT * FROM speaker_submissions WHERE submission_no=?",
            (submission_no,),
        ).fetchone()
    return {"ok": True, "submission": dict(row)}


@app.get("/api/admin/speakers/export.csv")
def api_admin_export_speakers_csv(
    token: Optional[str] = Query(default=None),
    x_admin_token: Optional[str] = Header(default=None),
):
    _check_admin(token, x_admin_token)
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM speaker_submissions ORDER BY id DESC").fetchall()

    status_map = {
        "NEW": "待联系",
        "CONTACTED": "已沟通",
        "CONFIRMED": "已确认入选",
        "ARCHIVED": "暂不安排",
    }
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "回执编号", "跟进状态", "提交时间", "姓名/称呼", "微信号/手机号",
        "阶段与研究方向", "论坛报名状态", "意向分享形式", "意向赛道",
        "拟分享主题", "核心分享提纲", "补充说明/链接", "筹备组备注"
    ])
    for r in rows:
        writer.writerow([
            r["submission_no"],
            status_map.get(r["status"], r["status"]),
            r["created_at"],
            r["name"],
            r["contact"],
            r["stage_field"],
            r["reg_status"],
            r["slot_type"],
            r["track"] or "",
            r["topic_title"],
            r["outline"],
            r["extra_note"] or "",
            r["admin_note"] or "",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="zhunyou_forum_speakers.csv"'},
    )


# Serve static website directly when running locally (http://127.0.0.1:8088)
if (SITE_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(SITE_DIR / "assets")), name="assets")


@app.get("/")
def serve_home():
    return FileResponse(str(SITE_DIR / "index.html"))


@app.get("/interviews.html")
def serve_interviews():
    return FileResponse(str(SITE_DIR / "interviews.html"))


@app.get("/speakers.html")
@app.get("/speakers")
def serve_speakers():
    return FileResponse(str(SITE_DIR / "speakers.html"))


@app.get("/admin.html")
@app.get("/admin")
def serve_admin():
    return FileResponse(str(SITE_DIR / "admin.html"))

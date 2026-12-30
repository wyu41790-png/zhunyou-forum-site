# -*- coding: utf-8 -*-
"""
SMTP official registration confirmation email sender for 自由与美·科研朋友圈.
Zero third-party dependencies (Python stdlib smtplib + ssl + email.mime).
Supports QQ Mail, QQ Exmail, Feishu Mail, NetEase 163, Aliyun Mail, etc.
"""
from __future__ import annotations

import asyncio
import html
import os
import smtplib
import ssl
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import List, Tuple


class ForumEmailSender:
    """Async wrapper over stdlib SMTP (SSL 465 or STARTTLS 587)."""

    def __init__(self) -> None:
        self.enabled = os.getenv("SMTP_ENABLED", "false").lower() == "true"
        self.host = os.getenv("SMTP_HOST", "").strip()
        self.port = int(os.getenv("SMTP_PORT", "465") or "465")
        self.user = os.getenv("SMTP_USER", "").strip()
        self.password = os.getenv("SMTP_PASS", "").strip()
        self.from_email = os.getenv("SMTP_FROM_EMAIL", "").strip() or self.user
        self.from_name = os.getenv("SMTP_FROM_NAME", "自由与美·科研朋友圈｜准有科言").strip()
        self.reply_to = os.getenv("SMTP_REPLY_TO", "").strip()

    def is_ready(self) -> bool:
        return self.enabled and bool(self.host and self.port and self.user and self.password and self.from_email)

    def _build_message(
        self,
        to_email: str,
        recipient_name: str,
        order_no: str,
        ticket_code: str,
        people_count: int,
        total_amount: int,
        paid_at: str,
        attendee_names: List[str],
    ) -> MIMEMultipart:
        msg = MIMEMultipart("alternative")
        subject = f"【报名成功】首届「自由与美·科研朋友圈」2027寒假论坛确认函｜凭证 {ticket_code}"
        msg["Subject"] = Header(subject, "utf-8")
        msg["From"] = formataddr((str(Header(self.from_name, "utf-8")), self.from_email))
        msg["To"] = to_email
        if self.reply_to:
            msg["Reply-To"] = self.reply_to

        names_str = "、".join(attendee_names) if attendee_names else recipient_name
        plain_body = (
            f"{recipient_name} 同学，你好：\n\n"
            f"恭喜你已成功报名首届「自由与美·科研朋友圈 — 2027 AI 时代下硕博生成长论坛」，缴费已确认、席位已为你锁定！\n\n"
            f"【参会电子凭证】\n"
            f"电子凭证号：{ticket_code}\n"
            f"订单编号：{order_no}\n"
            f"参会人员：{names_str}（共 {people_count} 人）\n"
            f"实付金额：¥{total_amount}\n"
            f"登记时间：{paid_at}\n\n"
            f"【活动基本信息】\n"
            f"论坛时间：2027 年 1 月 16 日—17 日（周六、周日两日全程）\n"
            f"举办城市：北京（高校附近青年空间，精确场地地址将在会前于交流群与邮件通知）\n"
            f"承办单位：北京准有科技有限公司\n\n"
            f"【温馨提示】\n"
            f"1. 请保存本邮件或截图电子凭证号 {ticket_code}，用于入群核验与现场签到；\n"
            f"2. 如尚未加入 80 人论坛交流群，请打开官网 https://forum.werdenai.com/ 扫码添加工作人员微信，备注「姓名 + {ticket_code}」优先通过；\n"
            f"3. 如需补开发票或修改信息，可直接联系群内工作人员。\n\n"
            f"一月北京见！\n"
            f"自由与美·科研朋友圈 筹备组｜北京准有科技有限公司\n"
        )

        e_name = html.escape(recipient_name)
        e_ticket = html.escape(ticket_code)
        e_order = html.escape(order_no)
        e_names = html.escape(names_str)
        e_paid = html.escape(paid_at)

        html_body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8" /></head>
<body style="margin:0;padding:24px 12px;background:#F6F3EC;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;color:#2C3339;line-height:1.75;">
  <div style="max-width:600px;margin:0 auto;background:#FCFBF8;border:1px solid #DDD6C9;border-top:4px solid #A83B28;padding:32px 28px;">
    <div style="font-size:12px;letter-spacing:2px;color:#A83B28;font-weight:700;margin-bottom:8px;">CONFIRMED · 报名确认函</div>
    <h1 style="margin:0 0 12px;font-size:24px;color:#171B1E;font-family:'Noto Serif SC','Songti SC',serif;">恭喜报名成功，一月北京见</h1>
    <p style="margin:0 0 20px;font-size:14px;color:#4B5259;">
      <strong>{e_name}</strong> 你好！你的缴费已确认，首届「自由与美·科研朋友圈 — 2027 AI 时代下硕博生成长论坛」参会席位已为你正式锁定。
    </p>

    <div style="background:#EFEAE0;border-left:3px solid #A83B28;padding:18px 20px;margin:0 0 22px;">
      <div style="font-size:12px;color:#5A626A;margin-bottom:4px;">专属电子凭证号（请妥善保存用于入群与签到）</div>
      <div style="font-size:26px;font-weight:800;letter-spacing:2px;color:#A83B28;font-family:Consolas,Menlo,monospace;margin-bottom:12px;">{e_ticket}</div>
      <table style="width:100%;border-collapse:collapse;font-size:13px;color:#2C3339;">
        <tr><td style="padding:4px 0;color:#5A626A;width:90px;">订单编号</td><td style="padding:4px 0;font-family:Consolas,monospace;">{e_order}</td></tr>
        <tr><td style="padding:4px 0;color:#5A626A;">参会人员</td><td style="padding:4px 0;"><strong>{e_names}</strong>（共 {people_count} 人）</td></tr>
        <tr><td style="padding:4px 0;color:#5A626A;">实付金额</td><td style="padding:4px 0;"><strong>¥{total_amount:,}</strong>（已确认到账）</td></tr>
        <tr><td style="padding:4px 0;color:#5A626A;">登记时间</td><td style="padding:4px 0;font-family:Consolas,monospace;">{e_paid}</td></tr>
      </table>
    </div>

    <div style="border-top:1px solid #E5DFD3;padding-top:16px;margin-bottom:18px;font-size:13.5px;">
      <div style="font-weight:700;color:#171B1E;margin-bottom:8px;">活动核心信息</div>
      <div style="margin-bottom:4px;"><strong>时间：</strong>2027 年 1 月 16 日—17 日（周六、周日两日全程）</div>
      <div style="margin-bottom:4px;"><strong>地点：</strong>北京 · 高校附近青年空间（精确地址与交通指引将在会前于群内及邮件同步）</div>
      <div><strong>承办：</strong>北京准有科技有限公司（可开具正规会议费数电发票）</div>
    </div>

    <div style="background:#F6F3EC;border:1px solid #E5DFD3;padding:14px 16px;font-size:13px;color:#4B5259;margin-bottom:22px;">
      <strong>下一步提示：</strong>若你尚未加入论坛交流群，请访问官网 <a href="https://forum.werdenai.com/" style="color:#A83B28;text-decoration:underline;">https://forum.werdenai.com/</a> 扫码添加工作人员微信，备注「<strong>{e_name} + {e_ticket}</strong>」即可优先入群，提前参与圆桌议题共创。
    </div>

    <div style="font-size:12px;color:#7B828A;border-top:1px solid #E5DFD3;padding-top:14px;">
      此邮件由报名系统自动发送，请勿直接回复。如有疑问请联系工作人员微信。<br />
      自由与美·科研朋友圈 筹备组 · 北京准有科技有限公司
    </div>
  </div>
</body>
</html>"""

        msg.attach(MIMEText(plain_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))
        return msg

    def _send_sync(self, to_email: str, msg: MIMEMultipart) -> Tuple[bool, str]:
        try:
            ctx = ssl.create_default_context()
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=15, context=ctx) as server:
                    server.login(self.user, self.password)
                    server.sendmail(self.from_email, [to_email], msg.as_string())
            else:
                with smtplib.SMTP(self.host, self.port, timeout=15) as server:
                    server.ehlo()
                    server.starttls(context=ctx)
                    server.ehlo()
                    server.login(self.user, self.password)
                    server.sendmail(self.from_email, [to_email], msg.as_string())
            return True, "OK"
        except Exception as exc:
            return False, str(exc)[:140]

    async def send_confirmation(
        self,
        to_email: str,
        recipient_name: str,
        order_no: str,
        ticket_code: str,
        people_count: int,
        total_amount: int,
        paid_at: str,
        attendee_names: List[str],
    ) -> Tuple[bool, str]:
        if not self.is_ready():
            return False, "SMTP 邮件服务尚未启用或参数未配置完整"
        to_addr = (to_email or "").strip()
        if not to_addr or "@" not in to_addr:
            return False, "邮箱地址为空或格式无效"
        msg = self._build_message(
            to_email=to_addr,
            recipient_name=recipient_name,
            order_no=order_no,
            ticket_code=ticket_code,
            people_count=people_count,
            total_amount=total_amount,
            paid_at=paid_at,
            attendee_names=attendee_names,
        )
        return await asyncio.to_thread(self._send_sync, to_addr, msg)

import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

SENDGRID_API_URL = "https://api.sendgrid.com/v3/mail/send"


def _split_address(address):
    name, email = parseaddr(address)
    return {"email": email, "name": name} if name else {"email": email}


def _to_recipient_list(addresses):
    return [{"email": address} for address in addresses]


def _text_and_html(message):
    """回傳 (純文字, HTML)。EmailMultiAlternatives 的 HTML 版放在 alternatives；
    只有 HTML 的信（content_subtype='html'）body 本身就是 HTML。沒有的那個是 None。"""
    if getattr(message, "content_subtype", "plain") == "html":
        return None, message.body
    html = next(
        (content for content, mimetype in getattr(message, "alternatives", []) if mimetype == "text/html"),
        None,
    )
    return message.body, html


class SendGridEmailBackend(BaseEmailBackend):
    """
    透過 SendGrid HTTP API（走 port 443）寄信。

    Render 免費方案的防火牆會擋掉傳統 SMTP 的 587/465，改用 HTTPS API
    呼叫 SendGrid 才能在上面正常寄信。SendGrid 的 Single Sender Verification
    只需要驗證單一信箱（不用擁有網域），適合我們沒有自己網域的情況。
    """

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        api_key = getattr(settings, "SENDGRID_API_KEY", "")
        if not api_key:
            if not self.fail_silently:
                raise ValueError("SENDGRID_API_KEY 未設定，無法透過 SendGrid 寄信")
            return 0

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        sent_count = 0
        for message in email_messages:
            personalization = {"to": _to_recipient_list(message.to)}
            if message.cc:
                personalization["cc"] = _to_recipient_list(message.cc)
            if message.bcc:
                personalization["bcc"] = _to_recipient_list(message.bcc)

            text, html = _text_and_html(message)
            # SendGrid 規定純文字要排在 HTML 前面
            content = [{"type": "text/plain", "value": text}] if text is not None else []
            if html is not None:
                content.append({"type": "text/html", "value": html})

            payload = {
                "personalizations": [personalization],
                "from": _split_address(message.from_email),
                "subject": message.subject,
                "content": content,
            }

            if message.reply_to:
                payload["reply_to"] = _split_address(message.reply_to[0])

            try:
                response = requests.post(SENDGRID_API_URL, json=payload, headers=headers, timeout=10)
                response.raise_for_status()
                sent_count += 1
            except requests.RequestException as e:
                # SendGrid 的錯誤原因（例如寄件人沒通過 Single Sender Verification、
                # API key 權限不足）寫在 response body 裡，一併記下來才查得到
                body = e.response.text if e.response is not None else ""
                logger.exception(
                    "透過 SendGrid 寄信失敗：subject=%s, response=%s",
                    message.subject, body,
                )
                if not self.fail_silently:
                    raise

        return sent_count


BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


def _brevo_recipients(addresses):
    return [_split_address(address) for address in addresses]


class BrevoEmailBackend(BaseEmailBackend):
    """
    透過 Brevo（原 Sendinblue）的 HTTP API 寄信，跟 SendGrid 一樣走 port 443，不受 Render 擋 SMTP 影響。

    寄件人（DEFAULT_FROM_EMAIL）要先在 Brevo 後台 Senders 驗證過，否則 Brevo 會拒絕寄出。
    """

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        api_key = getattr(settings, "BREVO_API_KEY", "")
        if not api_key:
            if not self.fail_silently:
                raise ValueError("BREVO_API_KEY 未設定，無法透過 Brevo 寄信")
            return 0

        headers = {
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        sent_count = 0
        for message in email_messages:
            text, html = _text_and_html(message)
            payload = {
                "sender": _split_address(message.from_email),
                "to": _brevo_recipients(message.to),
                "subject": message.subject,
            }
            if text is not None:
                payload["textContent"] = text
            if html is not None:
                payload["htmlContent"] = html
            if message.cc:
                payload["cc"] = _brevo_recipients(message.cc)
            if message.bcc:
                payload["bcc"] = _brevo_recipients(message.bcc)
            if message.reply_to:
                payload["replyTo"] = _split_address(message.reply_to[0])

            try:
                response = requests.post(BREVO_API_URL, json=payload, headers=headers, timeout=10)
                response.raise_for_status()
                sent_count += 1
            except requests.RequestException as e:
                # Brevo 的錯誤原因（例如寄件人沒驗證、API key 錯誤、額度用完）寫在 response body 裡
                body = e.response.text if e.response is not None else ""
                logger.exception(
                    "透過 Brevo 寄信失敗：subject=%s, response=%s",
                    message.subject, body,
                )
                if not self.fail_silently:
                    raise

        return sent_count

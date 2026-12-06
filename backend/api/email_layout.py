"""
信件的共用版型：同一份內容產生純文字版和 HTML 版，一起寄出（收信軟體不支援 HTML 時顯示純文字）。

HTML 版有 logo、驗證碼大字框、按鈕和底部小字。信件軟體對 CSS 支援很差（尤其 Outlook），
所以只用 table 排版和 inline style，不用 flex、class 或外部 CSS。
logo 圖片放在前端 frontend/public/email/，用 FRONTEND_BASE_URL 組出網址。

內容裡的使用者資料（姓名、退回原因等）一律經過 escape，不會被當成 HTML。
"""
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils.html import escape

SIGNATURE = 'ShareBuy 團隊'
AUTO_MAIL_NOTICE = '這封信由 ShareBuy 系統自動寄出，請勿直接回覆。'

# 跟前端 frontend/src/index.css 的品牌色一致
BRAND = '#6E64AF'
BRAND_DARK = '#504785'
BRAND_SOFT = '#ECEAF6'
PAGE_BG = '#F4F3F9'
INK = '#1F1D2B'
MUTED = '#6B6880'
FAINT = '#9A97AB'
BORDER = '#E6E4EF'
FONT = "'PingFang TC','Microsoft JhengHei','Noto Sans TC',Helvetica,Arial,sans-serif"


def _html_text(text):
    return escape(text).replace('\n', '<br>')


def _asset_url(name):
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}/email/{name}"


def render_text(*, greeting, intro=(), code=None, code_label='驗證碼', details=(), button=None,
                outro=(), note=None, signature=SIGNATURE):
    parts = [f'{greeting}']
    parts += list(intro)
    if code:
        parts.append(f'{code_label}：{code}')
    if details:
        parts.append('\n'.join(f'{label}：{value}' for label, value in details))
    if button:
        label, url = button
        parts.append(f'{label}：\n{url}')
    parts += list(outro)
    if note:
        parts.append(note)
    parts.append(signature)
    parts.append(f'—\n{AUTO_MAIL_NOTICE}')
    return '\n\n'.join(parts)


def render_html(*, subject, greeting, intro=(), code=None, code_label='驗證碼', details=(), button=None,
                outro=(), note=None, signature=SIGNATURE, preheader=''):
    def paragraph(text, top=16):
        return (f'<p style="margin:{top}px 0 0;font-size:15px;line-height:1.75;color:{INK};">'
                f'{_html_text(text)}</p>')

    blocks = [f'<p style="margin:0;font-size:16px;font-weight:700;color:{INK};">{_html_text(greeting)}</p>']
    blocks += [paragraph(text) for text in intro]

    if code:
        blocks.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:24px;">'
            f'<tr><td align="center" style="background:{BRAND_SOFT};border-radius:14px;padding:20px 12px;">'
            f'<div style="font-size:13px;color:{MUTED};font-weight:700;">{escape(code_label)}</div>'
            f'<div style="margin-top:6px;font-size:34px;line-height:1.2;font-weight:800;letter-spacing:8px;'
            f'color:{BRAND_DARK};font-family:Menlo,Consolas,monospace;">{escape(code)}</div>'
            f'</td></tr></table>'
        )

    if details:
        rows = ''.join(
            f'<tr><td style="padding:8px 0;font-size:14px;color:{MUTED};white-space:nowrap;vertical-align:top;">'
            f'{escape(label)}</td>'
            f'<td style="padding:8px 0 8px 16px;font-size:14px;color:{INK};font-weight:700;word-break:break-all;">'
            f'{_html_text(str(value))}</td></tr>'
            for label, value in details
        )
        blocks.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="margin-top:20px;border-top:1px solid {BORDER};border-bottom:1px solid {BORDER};">{rows}</table>'
        )

    if button:
        label, url = button
        blocks.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:28px auto 0;">'
            f'<tr><td align="center" style="background:{BRAND};border-radius:12px;">'
            f'<a href="{escape(url)}" target="_blank" style="display:inline-block;padding:14px 32px;'
            f'font-size:15px;font-weight:700;color:#FFFFFF;text-decoration:none;">{escape(label)}</a>'
            f'</td></tr></table>'
            f'<p style="margin:14px 0 0;font-size:12px;line-height:1.6;color:{FAINT};text-align:center;">'
            f'按鈕沒有反應的話，請複製這個網址到瀏覽器打開：<br>'
            f'<a href="{escape(url)}" style="color:{BRAND};word-break:break-all;">{escape(url)}</a></p>'
        )

    blocks += [paragraph(text, top=20 if i == 0 else 16) for i, text in enumerate(outro)]
    blocks.append(paragraph(signature, top=28))

    if note:
        blocks.append(
            f'<p style="margin:28px 0 0;padding-top:16px;border-top:1px solid {BORDER};'
            f'font-size:12px;line-height:1.7;color:{FAINT};">{_html_text(note)}</p>'
        )

    return f'''<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(subject)}</title>
</head>
<body style="margin:0;padding:0;background:{PAGE_BG};">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{escape(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAGE_BG};font-family:{FONT};">
<tr><td align="center" style="padding:32px 16px;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;">
    <tr><td align="center" style="padding-bottom:20px;">
      <table role="presentation" cellpadding="0" cellspacing="0"><tr>
        <td style="vertical-align:middle;"><img src="{_asset_url('logo.jpg')}" width="44" height="44" alt=""
          style="display:block;border:0;border-radius:12px;"></td>
        <td style="vertical-align:middle;padding-left:10px;"><img src="{_asset_url('wordmark.png')}" width="124" height="30"
          alt="ShareBuy" style="display:block;border:0;font-size:22px;font-weight:800;color:{BRAND_DARK};"></td>
      </tr></table>
    </td></tr>
    <tr><td style="background:#FFFFFF;border-radius:20px;padding:36px 32px;border:1px solid {BORDER};">
      {''.join(blocks)}
    </td></tr>
    <tr><td align="center" style="padding:20px 8px 0;font-size:12px;line-height:1.7;color:{FAINT};">
      {escape(AUTO_MAIL_NOTICE)}<br>&copy; ShareBuy
    </td></tr>
  </table>
</td></tr>
</table>
</body>
</html>'''


def send_branded_mail(*, subject, to, greeting, intro=(), code=None, code_label='驗證碼', details=(),
                      button=None, outro=(), note=None, signature=SIGNATURE, preheader=None):
    """
    用共用版型寄信。寄信失敗會往上拋（fail_silently=False），要不要吞掉由呼叫端決定。

    intro / outro：驗證碼和按鈕前後的段落；details：(標題, 內容) 的清單，排成表格；
    button：(按鈕文字, 網址)；note：底部灰色小字（例如「不是您本人的操作請忽略」）。
    """
    content = dict(greeting=greeting, intro=intro, code=code, code_label=code_label, details=details,
                   button=button, outro=outro, note=note, signature=signature)
    if preheader is None:
        preheader = f'{code_label}：{code}' if code else (intro[0] if intro else '')
    message = EmailMultiAlternatives(
        subject=subject,
        body=render_text(**content),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=list(to),
    )
    message.attach_alternative(render_html(subject=subject, preheader=preheader, **content), 'text/html')
    return message.send(fail_silently=False)

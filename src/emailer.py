from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import date
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from html import escape
from urllib.parse import urlsplit

from .config import MAIL_CC, MAIL_FROM, MAIL_TO, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER
from .models import Article

logger = logging.getLogger(__name__)


def _plain_body(articles: list[Article]) -> str:
    lines = [
        f"=== News - {len(articles)} new result{'s' if len(articles) != 1 else ''} ===",
        "",
    ]
    for article in articles:
        lines.append(article.title)
        lines.append(f"- {article.source}")
        if article.snippet:
            lines.append(article.snippet)
        lines.append(article.url)
        if article.also:
            lines.append(f"Also covered by: {', '.join(map(_plain_outlet, article.also))}")
        lines.append("")
        lines.append("-" * 40)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _is_linkable(url: str) -> bool:
    try:
        return urlsplit(url).scheme in {"http", "https"}
    except ValueError:
        return False


def _plain_outlet(article: Article) -> str:
    return f"{article.source} ({article.url})" if _is_linkable(article.url) else article.source


def _html_link(url: str, text: str) -> str:
    if not _is_linkable(url):
        return escape(text)
    return f"<a href='{escape(url, quote=True)}'>{escape(text)}</a>"


def _html_also(article: Article) -> str:
    if not article.also:
        return ""
    links = ", ".join(_html_link(other.url, other.source) for other in article.also)
    return f"<p style='margin:8px 0 0 0;color:#666'>Also covered by: {links}</p>"


def _html_body(articles: list[Article]) -> str:
    items = []
    for article in articles:
        snippet = f"<p>{escape(article.snippet)}</p>" if article.snippet else ""
        items.append(
            "<div style='margin:0 0 24px 0;padding:0 0 16px 0;border-bottom:1px solid #e0e0e0'>"
            f"<p style='margin:0 0 4px 0'><strong>"
            f"{_html_link(article.url, article.title)}"
            "</strong></p>"
            f"<p style='margin:0 0 8px 0;color:#666'>{escape(article.source)}"
            f" · {escape(article.feed)}</p>"
            f"{snippet}"
            f"{_html_also(article)}"
            "</div>"
        )
    joined = "".join(items)
    return (
        "<div style='font-family:Arial,sans-serif;max-width:640px;color:#222'>"
        f"<p><strong>News — {len(articles)} new "
        f"result{'s' if len(articles) != 1 else ''}</strong></p>"
        f"{joined}"
        "<p style='color:#888;font-size:12px'>RummerLab media digest · "
        "Google News, Bing, The Conversation, GDELT, optional Guardian/NewsAPI</p>"
        "</div>"
    )


def _utf8_safe(text: str) -> str:
    # Feeds can yield lone surrogates, which cannot be encoded.
    return text.encode("utf-8", "replace").decode("utf-8")


def _build_message(articles: list[Article], sender: str) -> EmailMessage:
    today = date.today().isoformat()
    subject = f"RummerLab media digest — {len(articles)} new result{'s' if len(articles) != 1 else ''} ({today})"
    # 7bit makes non-ASCII bodies transfer-encoded, so the server needs no 8BITMIME.
    message = EmailMessage(policy=policy.default.clone(cte_type="7bit"))
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(MAIL_TO)
    if MAIL_CC:
        message["Cc"] = ", ".join(MAIL_CC)
    message["Date"] = formatdate(localtime=True)
    # The default domain would be this machine's hostname.
    domain = parseaddr(sender)[1].rpartition("@")[2] or "localhost"
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(_utf8_safe(_plain_body(articles)))
    message.add_alternative(_utf8_safe(_html_body(articles)), subtype="html")
    return message


def _deliver(message: EmailMessage, sender: str, recipients: list[str]) -> dict:
    """Send the message and return the refused recipients; raise if not accepted."""
    context = ssl.create_default_context()
    if SMTP_PORT == 465:
        smtp = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30, context=context)
    else:
        smtp = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
    try:
        if SMTP_PORT != 465:
            smtp.starttls(context=context)
        smtp.login(SMTP_USER, SMTP_PASSWORD)
        return smtp.send_message(message, from_addr=sender, to_addrs=recipients)
    finally:
        _disconnect(smtp)


def _disconnect(smtp: smtplib.SMTP) -> None:
    # Never raises: after acceptance an error here would cause a resend,
    # and before it, it would hide the real failure.
    try:
        smtp.quit()
    except (smtplib.SMTPException, OSError) as exc:
        logger.warning("Error closing the SMTP connection: %s", type(exc).__name__)
    finally:
        smtp.close()


def send_digest(articles: list[Article]) -> None:
    if not SMTP_USER or not SMTP_PASSWORD:
        raise RuntimeError("SMTP_USER and SMTP_PASSWORD are required to send email")
    if not MAIL_TO:
        raise RuntimeError("MAIL_TO is empty")

    sender = MAIL_FROM or SMTP_USER
    recipients = [*MAIL_TO, *MAIL_CC]
    try:
        refused = _deliver(_build_message(articles, sender), sender, recipients)
    except smtplib.SMTPRecipientsRefused as exc:
        # The original error lists the addresses, which must not reach the logs.
        raise RuntimeError(
            f"All {len(exc.recipients)} recipient(s) were refused by the SMTP server"
        ) from None
    if refused:
        logger.warning("%d recipient(s) refused by the SMTP server", len(refused))
    logger.info("Sent digest to %d recipient(s)", len(recipients) - len(refused))

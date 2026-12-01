"""Email notifications for reagent orders. User-entered text is HTML-escaped."""

from dataclasses import dataclass
from html import escape

from app.core.config import settings
from app.services.email import _send_invite_or_reset


@dataclass
class OrderEmail:
    to: str
    subject: str
    html: str


def _layout(heading: str, lines: list[str]) -> str:
    body = "".join(f"<p>{line}</p>" for line in lines)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">'
        f"<h2>{heading}</h2>{body}"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{settings.APP_URL}/orders" style="background:#2563eb;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Open Orders</a></p>'
        "</div>"
    )


def order_requested_email(to: str, item: str, quantity: int, requester: str) -> OrderEmail:
    item, requester = escape(item), escape(requester)
    return OrderEmail(
        to=to,
        subject=f"LabAid: order request for {item}",
        html=_layout("New order request", [f"{requester} requested {quantity} &times; {item}. It is waiting for approval."]),
    )


def order_status_email(to: str, item: str, quantity: int, status: str, detail: str | None = None) -> OrderEmail:
    item = escape(item)
    lines = [f"Your order for {quantity} &times; {item} is now <strong>{escape(status)}</strong>."]
    if detail:
        lines.append(escape(detail))
    return OrderEmail(to=to, subject=f"LabAid: order {status} for {item}", html=_layout(f"Order {status}", lines))


def send_order_emails(emails: list[OrderEmail]) -> None:
    for email in emails:
        _send_invite_or_reset(email.to, email.subject, email.html)

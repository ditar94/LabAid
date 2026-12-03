"""Email notifications for reagent orders. User-entered text is HTML-escaped in the body; subjects are plain text."""

from dataclasses import dataclass
from html import escape

from app.core.config import settings
from app.services.email import _send_invite_or_reset, email_logo_html
from app.services.supply_service import pluralize


@dataclass
class OrderEmail:
    """One rendered email, built inside the request and sent later from a background task."""

    to: str
    subject: str
    html: str


def _layout(heading: str, lines: list[str]) -> str:
    """Wrap already-escaped lines in the shared email layout with an Open Orders button."""
    body = "".join(f"<p>{line}</p>" for line in lines)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>{heading}</h2>{body}"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{settings.APP_URL}/orders" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Open Orders</a></p>'
        "</div>"
    )


def order_requested_email(to: str, item: str, quantity: int, requester: str) -> OrderEmail:
    """Tell an approver that a new order is waiting for approval."""
    return OrderEmail(
        to=to,
        subject=f"LabAid: order request for {item}",
        html=_layout("New order request", [f"{escape(requester)} requested {quantity} &times; {escape(item)}. It is waiting for approval."]),
    )


def order_ready_email(to: str, item: str, quantity: int, requester: str) -> OrderEmail:
    """Tell an approver that a new order skipped approval (the lab turned it off) and needs placing."""
    return OrderEmail(
        to=to,
        subject=f"LabAid: new order to place for {item}",
        html=_layout("New order to place", [f"{escape(requester)} added {quantity} &times; {escape(item)}. Your lab doesn't require approval, so it is ready to order."]),
    )


def order_low_stock_email(
    to: str, item: str, quantity: int, in_stock: int, reorder_point: int, needs_approval: bool,
    *, unit: str = "sealed vial", order_unit: str | None = None,
) -> OrderEmail:
    """Tell an approver that an item fell below its reorder point and LabAid added an order request for it.

    ``unit`` names what stock is counted in ("sealed vial", or a supply's
    "box"); ``order_unit`` what the request counts, when that differs (a
    supply ordered by the "case"). Nothing is sent to a vendor; the request
    waits on the Orders page like one a tech made.
    """
    next_step = "It is waiting for approval." if needs_approval else "Your lab doesn't require approval, so it is ready to order."
    requested = f"{quantity} {pluralize(order_unit, quantity)}" if order_unit else str(quantity)
    return OrderEmail(
        to=to,
        subject=f"LabAid: {item} needs ordering",
        html=_layout("Needs ordering", [
            f"{escape(item)} is down to {in_stock} {escape(pluralize(unit, in_stock))} (reorder at {reorder_point}), "
            f"so LabAid added an order request for {escape(requested)}. {next_step}",
        ]),
    )


# How each status reads after "was": "ordered" becomes "placed" so subjects
# don't say "order ordered".
_STATUS_PHRASE = {"ordered": "placed"}


def order_status_email(to: str, item: str, quantity: int, status: str, detail: str | None = None) -> OrderEmail:
    """Tell the requester their order changed status, with an optional detail such as a reason or date."""
    phrase = _STATUS_PHRASE.get(status, status)
    lines = [f"Your order for {quantity} &times; {escape(item)} was <strong>{escape(phrase)}</strong>."]
    if detail:
        lines.append(escape(detail))
    return OrderEmail(
        to=to,
        subject=f"LabAid: your order for {item} was {phrase}",
        html=_layout(f"Order {escape(phrase)}", lines),
    )


def send_order_emails(emails: list[OrderEmail]) -> None:
    """Send each email through the configured transport (console or Resend)."""
    for email in emails:
        _send_invite_or_reset(email.to, email.subject, email.html)

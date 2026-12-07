"""Account emails: invites, password resets, demo and trial welcomes, admin-access and
lab-deletion notices, support-ticket alerts to the team, and ticket answers to labs.

Each message is built as inline-styled HTML, because email clients ignore stylesheets.
User-supplied text (names, lab names, ticket text) is HTML-escaped in the body; subjects are
plain text and are not escaped. Sending goes through Resend in production; with
EMAIL_BACKEND=console (local and tests) the message is only logged.
"""

import logging
from html import escape
from urllib.parse import quote

from app.core.config import settings

logger = logging.getLogger(__name__)


def email_logo_html() -> str:
    """Header logo shared by every outgoing email.

    A PNG served from the app, because Gmail and Outlook don't render SVG images.
    """
    return (
        f'<img src="{settings.APP_URL}/email-logo.png" alt="LabAid" width="144" height="48" '
        'style="display:block;border:0;margin:0 0 24px">'
    )


def _send(subject: str, html_body: str) -> None:
    """Send a support-ticket notification to the team's support inbox (ADMIN_EMAIL).

    Uses the same backend as invites and resets, so production sends through
    Resend and local or staging runs only log it.
    """
    if not settings.ADMIN_EMAIL:
        return
    _send_invite_or_reset(settings.ADMIN_EMAIL, subject, html_body)


def notify_new_ticket(lab_name: str, user_name: str, subject: str, message: str) -> None:
    """Alert the LabAid support inbox that a lab opened a support ticket."""
    _send(
        f"[LabAid] New ticket from {lab_name}: {subject}",
        f"<h3>New Support Ticket</h3>"
        f"<p><strong>Lab:</strong> {escape(lab_name)}<br>"
        f"<strong>From:</strong> {escape(user_name)}<br>"
        f"<strong>Subject:</strong> {escape(subject)}</p>"
        f"<p>{escape(message)}</p>",
    )


def notify_ticket_reply(
    lab_name: str, user_name: str, ticket_subject: str, reply_message: str
) -> None:
    """Alert the LabAid support inbox that a lab user replied on a ticket."""
    _send(
        f"[LabAid] Reply on ticket: {ticket_subject}",
        f"<h3>New Reply on Ticket</h3>"
        f"<p><strong>Lab:</strong> {escape(lab_name)}<br>"
        f"<strong>From:</strong> {escape(user_name)}<br>"
        f"<strong>Ticket:</strong> {escape(ticket_subject)}</p>"
        f"<p>{escape(reply_message)}</p>",
    )


def _ticket_answered_html(full_name: str, ticket_subject: str, reply_message: str) -> str:
    """Body of the email telling a lab user that LabAid support answered their ticket."""
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<p>Hi {escape(full_name)},</p>"
        f"<p>LabAid support replied to your ticket <strong>{escape(ticket_subject)}</strong>:</p>"
        '<blockquote style="margin:16px 0;padding:12px 16px;border-left:3px solid #4338CA;'
        f'background:#f5f5ff;white-space:pre-wrap">{escape(reply_message)}</blockquote>'
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{settings.APP_URL}/tickets" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">View and reply</a></p>'
        '<p style="color:#666;font-size:13px">Reply in LabAid under Support, then Tickets. '
        "If the problem comes back after a ticket is resolved, reply there and it reopens.</p>"
        "</div>"
    )


def send_ticket_answered_email(to: str, full_name: str, ticket_subject: str, reply_message: str) -> bool:
    """Tell the person who opened a ticket that LabAid support replied, since labs otherwise only
    see replies by revisiting the Support page.
    """
    html = _ticket_answered_html(full_name, ticket_subject, reply_message)
    return _send_invite_or_reset(to, f"LabAid support replied: {ticket_subject}", html)


# ── Invite / Reset Email Backend ──────────────────────────────────────────


def _build_link(token: str) -> str:
    """Link to the set-password page carrying a one-time token; the token is URL-encoded so
    it survives any characters.
    """
    return f"{settings.APP_URL}/set-password?token={quote(token, safe='')}"


def _invite_html(full_name: str, link: str) -> str:
    """Body of the email inviting a new user to set their password."""
    full_name = escape(full_name)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Welcome to LabAid, {full_name}!</h2>"
        "<p>Your administrator has created an account for you. "
        "Click the button below to set your password and get started.</p>"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{link}" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Set Your Password</a></p>'
        "<p style=\"color:#666;font-size:13px\">This link expires in 24 hours. "
        "If you didn't expect this email, you can safely ignore it.</p>"
        "</div>"
    )


def _reset_html(full_name: str, link: str) -> str:
    """Body of the email sent when an admin resets a user's password."""
    full_name = escape(full_name)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Reset Your Password</h2>"
        f"<p>Hi {full_name}, your administrator has reset your password. "
        "Click the button below to set a new one.</p>"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{link}" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Set New Password</a></p>'
        "<p style=\"color:#666;font-size:13px\">This link expires in 24 hours. "
        "If you didn't request this, contact your administrator.</p>"
        "</div>"
    )


def _send_via_resend(to: str, subject: str, html_body: str) -> bool:
    """Send through Resend. Returns False instead of raising, so a mail outage never fails
    the action that triggered the email.
    """
    try:
        import resend
        resend.api_key = settings.RESEND_API_KEY
        result = resend.Emails.send({
            "from": "LabAid <team@mail.labaid.io>",
            "to": [to],
            "subject": subject,
            "html": html_body,
        })
        logger.info("Resend email sent: id=%s", getattr(result, "id", result))
        return True
    except Exception as exc:
        logger.error("Resend email failed: %s: %s", type(exc).__name__, exc)
        return False


def _send_via_console(to: str, subject: str, html_body: str) -> bool:
    """Development backend: log the subject instead of sending, so local runs and tests never email anyone."""
    logger.info("Email (console backend, not sent): %s", subject)
    return True


def _send_invite_or_reset(to: str, subject: str, html_body: str) -> bool:
    """Send one email through the configured backend (Resend or console). Despite the name,
    every account email uses it.
    """
    if settings.EMAIL_BACKEND == "resend":
        return _send_via_resend(to, subject, html_body)
    return _send_via_console(to, subject, html_body)


def send_invite_email(to: str, full_name: str, token: str) -> tuple[bool, str]:
    """Email a new user their set-password link.

    Returns whether it was sent and the link itself. The caller only shows the link to the
    admin when the console backend is in use (nothing was really sent), never in production
    responses.
    """
    link = _build_link(token)
    html = _invite_html(full_name, link)
    success = _send_invite_or_reset(to, "Welcome to LabAid — Set Your Password", html)
    return success, link


def send_reset_email(to: str, full_name: str, token: str) -> tuple[bool, str]:
    """Email a user the set-password link after an admin reset their password; returns
    (sent, link) like ``send_invite_email``.
    """
    link = _build_link(token) + "&mode=reset"
    html = _reset_html(full_name, link)
    success = _send_invite_or_reset(to, "LabAid — Reset Your Password", html)
    return success, link


def _forgot_password_html(full_name: str, link: str) -> str:
    """Body of the self-service "forgot password" email."""
    full_name = escape(full_name)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Reset Your Password</h2>"
        f"<p>Hi {full_name}, you requested a password reset. "
        "Click the button below to set a new password.</p>"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{link}" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Set New Password</a></p>'
        "<p style=\"color:#666;font-size:13px\">This link expires in 24 hours. "
        "If you didn't request this, you can safely ignore this email.</p>"
        "</div>"
    )


def send_forgot_password_email(to: str, full_name: str, token: str) -> tuple[bool, str]:
    """Email the reset link a user asked for from the sign-in page; returns (sent, link),
    and the caller never shows the link.
    """
    link = _build_link(token) + "&mode=reset"
    html = _forgot_password_html(full_name, link)
    success = _send_invite_or_reset(to, "LabAid — Reset Your Password", html)
    return success, link


def _demo_ready_html(login_link: str) -> str:
    """Body of the email carrying a visitor's one-click sign-in link to their demo lab."""
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        "<h2>Your LabAid Demo Is Ready!</h2>"
        "<p>A demo slot just opened up. Click below to log in and start exploring — "
        "you'll have 72 hours of full access.</p>"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{login_link}" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Log In to Your Demo</a></p>'
        '<p style="color:#666;font-size:13px">This link expires in 15 minutes. '
        "If it expires, just visit labaid.io and enter your email again.</p>"
        "</div>"
    )


def _trial_welcome_html(full_name: str, trial_end_date: str) -> str:
    """Body of the welcome email for a new lab's free trial, naming the day it ends."""
    full_name = escape(full_name)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Welcome to LabAid, {full_name}!</h2>"
        "<p>Your 7-day free trial is now active. You have full access to everything LabAid offers:</p>"
        '<ul style="color:#374151;line-height:1.8">'
        "<li>Barcode scanning on any device</li>"
        "<li>Full vial lifecycle tracking</li>"
        "<li>Expiration tracking &amp; alerts</li>"
        "<li>Visual storage grid mapping</li>"
        "<li>Immutable audit trail</li>"
        "<li>Role-based access control</li>"
        "</ul>"
        f'<p style="margin:24px 0;padding:16px;background:#f0fdf4;border-radius:8px;'
        f'border:1px solid #bbf7d0;color:#15803d;font-weight:600">'
        f"Your trial ends on {trial_end_date}.</p>"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{settings.APP_URL}" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Go to LabAid</a></p>'
        '<p style="color:#666;font-size:13px">Questions? Open a '
        "support ticket from within the app.</p>"
        "</div>"
    )


def send_trial_welcome_email(to: str, full_name: str, trial_end_date: str) -> bool:
    """Welcome a lab admin who just started a trial and tell them when it ends."""
    html = _trial_welcome_html(full_name, trial_end_date)
    return _send_invite_or_reset(to, "Welcome to LabAid — Your 7-Day Trial Starts Now", html)


def _admin_access_changed_html(full_name: str, actor_name: str, change: str) -> str:
    """Body of the notice to a lab admin whose admin access another admin removed."""
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<p>Hi {escape(full_name)},</p>"
        f"<p>{escape(actor_name)}, a lab admin in your lab, {escape(change)} in LabAid.</p>"
        "<p>If this wasn't expected, talk to the other admins in your lab.</p>"
        "</div>"
    )


def send_admin_access_changed_email(to: str, full_name: str, actor_name: str, change: str) -> bool:
    """Tell a lab admin that another admin demoted or deactivated them."""
    html = _admin_access_changed_html(full_name, actor_name, change)
    return _send_invite_or_reset(to, "Your LabAid admin access changed", html)


def send_demo_ready_email(to: str, login_link: str) -> bool:
    """Send a demo visitor the sign-in link to their demo lab."""
    html = _demo_ready_html(login_link)
    return _send_invite_or_reset(to, "Your LabAid Demo Is Ready", html)


def _deletion_request_html(lab_name: str) -> str:
    """Body of the email asking a lab admin to confirm deleting their lab's data, linking to
    the confirmation page.
    """
    confirm_link = f"{settings.APP_URL}/confirm-deletion"
    lab_name = escape(lab_name)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Action Required: Confirm Data Deletion</h2>"
        f"<p>A deletion request has been submitted for your lab <strong>{lab_name}</strong>.</p>"
        "<p><strong>The following data will be permanently deleted:</strong></p>"
        '<ul style="color:#374151;line-height:1.8">'
        "<li>Antibody catalog and inventory records</li>"
        "<li>Lot tracking data and vial records</li>"
        "<li>Uploaded QC documents and files</li>"
        "<li>Storage configurations</li>"
        "<li>Stripe billing customer and subscription data</li>"
        "<li>User login credentials (access will be revoked)</li>"
        "</ul>"
        "<p><strong>The following will be retained for compliance:</strong></p>"
        '<ul style="color:#374151;line-height:1.8">'
        "<li>Audit log entries (with user names for traceability)</li>"
        "</ul>"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{confirm_link}" style="background:#dc2626;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Review &amp; Confirm Deletion</a></p>'
        '<p style="color:#666;font-size:13px">You will need to log in and type your lab name '
        "to confirm. If you did not request this, contact us immediately at "
        '<a href="mailto:support@labaid.io">support@labaid.io</a>.</p>'
        "</div>"
    )


def send_deletion_request_email(to: str, lab_name: str) -> bool:
    """Ask the lab admin to confirm a data deletion request; nothing is deleted until they confirm."""
    html = _deletion_request_html(lab_name)
    return _send_invite_or_reset(to, f"LabAid — Action Required: Confirm Data Deletion for {lab_name}", html)


def _deletion_confirmation_html(lab_name: str, deleted_date: str) -> str:
    """Body of the notice that a lab's data was deleted, explaining which minimal records
    are kept for traceability.
    """
    lab_name = escape(lab_name)
    return (
        '<div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Your LabAid Account Data Has Been Deleted</h2>"
        f"<p>This confirms that business data associated with <strong>{lab_name}</strong> "
        f"has been permanently deleted from LabAid as of {deleted_date}.</p>"
        "<p><strong>The following data has been removed:</strong></p>"
        '<ul style="color:#374151;line-height:1.8">'
        "<li>User login credentials (access revoked)</li>"
        "<li>Antibody catalog and inventory records</li>"
        "<li>Lot tracking data and vial records</li>"
        "<li>Uploaded QC documents and files</li>"
        "<li>Storage configurations</li>"
        "<li>Stripe billing customer and subscription data</li>"
        "</ul>"
        '<p style="color:#666;font-size:13px">Per our '
        '<a href="https://labaid.io/privacy">Privacy Policy</a>, '
        "user names and audit log entries are retained in minimal form "
        "to maintain data integrity and traceability.</p>"
        '<p style="color:#666;font-size:13px">If you have any questions, contact us at '
        '<a href="mailto:support@labaid.io">support@labaid.io</a>.</p>'
        "</div>"
    )


def send_deletion_confirmation_email(to: str, lab_name: str, deleted_date: str) -> bool:
    """Tell the lab admin their lab's data was deleted."""
    html = _deletion_confirmation_html(lab_name, deleted_date)
    return _send_invite_or_reset(to, f"LabAid — Your account data for {lab_name} has been deleted", html)

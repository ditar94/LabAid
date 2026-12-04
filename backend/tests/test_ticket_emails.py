"""Support-ticket notifications go to the support inbox through the configured email backend."""

from unittest.mock import patch

from app.core.config import settings


def _create_ticket(client, auth_headers, admin_email, backend="resend"):
    """Open a support ticket with the given admin address and email backend, with Resend
    mocked; return the Resend mock.
    """
    with patch.object(settings, "ADMIN_EMAIL", admin_email), \
            patch.object(settings, "EMAIL_BACKEND", backend), \
            patch("app.services.email._send_via_resend", return_value=True) as resend:
        res = client.post("/api/tickets/", json={"subject": "Scanner issue", "message": "It beeps"},
                          headers=auth_headers)
    assert res.status_code == 200
    return resend


def test_new_ticket_emails_support_inbox(client, auth_headers, lab):
    resend = _create_ticket(client, auth_headers, "support@example.com")

    resend.assert_called_once()
    to, subject, body = resend.call_args.args
    assert to == "support@example.com"
    assert subject == "[LabAid] New ticket from Test Lab: Scanner issue"
    assert "It beeps" in body


def test_no_email_without_support_inbox(client, auth_headers, lab):
    resend = _create_ticket(client, auth_headers, None)

    resend.assert_not_called()


def test_console_backend_does_not_send(client, auth_headers, lab):
    resend = _create_ticket(client, auth_headers, "support@example.com", backend="console")

    resend.assert_not_called()

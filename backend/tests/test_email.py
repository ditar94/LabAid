"""Tests that customer emails escape names and other user text in the body (not the
subject), never log addresses or links, and show the logo.
"""

from unittest.mock import patch

from app.services import email


PAYLOAD = '<img src=x onerror="alert(1)">'
ESCAPED = "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"


def test_invite_html_escapes_name():
    html = email._invite_html(PAYLOAD, "https://example.com/set-password?token=t")
    assert PAYLOAD not in html
    assert ESCAPED in html


def test_reset_and_forgot_password_html_escape_name():
    for build in (email._reset_html, email._forgot_password_html):
        html = build(PAYLOAD, "https://example.com/set-password?token=t")
        assert PAYLOAD not in html
        assert ESCAPED in html


def test_trial_welcome_html_escapes_name():
    html = email._trial_welcome_html(PAYLOAD, "Jan 1, 2027")
    assert PAYLOAD not in html
    assert ESCAPED in html


def test_deletion_emails_escape_lab_name():
    for html in (
        email._deletion_request_html(PAYLOAD),
        email._deletion_confirmation_html(PAYLOAD, "Jan 1, 2027"),
    ):
        assert PAYLOAD not in html
        assert ESCAPED in html


def test_plain_names_unchanged():
    html = email._invite_html("Dana Smith", "https://example.com/x")
    assert "Welcome to LabAid, Dana Smith!" in html


@patch("app.services.email._send")
def test_ticket_notifications_escape_user_content(mock_send):
    email.notify_new_ticket(PAYLOAD, PAYLOAD, PAYLOAD, PAYLOAD)
    email.notify_ticket_reply(PAYLOAD, PAYLOAD, PAYLOAD, PAYLOAD)
    assert mock_send.call_count == 2
    for call in mock_send.call_args_list:
        subject, body = call.args
        assert PAYLOAD in subject
        assert ESCAPED not in subject
        assert PAYLOAD not in body
        assert ESCAPED in body


@patch("app.services.email._send")
def test_ticket_subject_keeps_ampersand_unescaped(mock_send):
    email.notify_new_ticket("Smith & Jones", "Dana", "Q&A", "body")
    subject, body = mock_send.call_args.args
    assert subject == "[LabAid] New ticket from Smith & Jones: Q&A"
    assert "Smith &amp; Jones" in body


@patch("app.services.email.settings")
def test_console_backend_logs_neither_address_nor_link(mock_settings, caplog):
    mock_settings.EMAIL_BACKEND = "console"
    mock_settings.APP_URL = "https://app.example.com"
    with caplog.at_level("DEBUG"):
        email.send_forgot_password_email("person@example.com", "Dana", "secret-token-123")
        email.send_invite_email("person@example.com", "Dana", "secret-token-456")
    assert "person@example.com" not in caplog.text
    assert "secret-token" not in caplog.text


def test_deletion_request_subject_uses_raw_lab_name():
    with patch("app.services.email._send_invite_or_reset") as mock_send:
        email.send_deletion_request_email("a@example.com", "Smith & Jones")
    _, subject, html = mock_send.call_args.args
    assert subject.endswith("Smith & Jones")
    assert "Smith &amp; Jones" in html


def test_every_customer_email_shows_the_logo():
    from app.services import order_email

    logo = 'src="' + email.settings.APP_URL + '/email-logo.png"'
    bodies = [
        email._invite_html("Dana", "https://example.com/x"),
        email._reset_html("Dana", "https://example.com/x"),
        email._forgot_password_html("Dana", "https://example.com/x"),
        email._demo_ready_html("https://example.com/x"),
        email._trial_welcome_html("Dana", "Jan 1, 2027"),
        email._deletion_request_html("Lab"),
        email._deletion_confirmation_html("Lab", "Jan 1, 2027"),
        order_email.order_requested_email("a@example.com", "CD3", 1, "Dana").html,
    ]
    for html in bodies:
        assert logo in html

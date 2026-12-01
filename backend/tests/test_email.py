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
    for call in mock_send.call_args_list:
        subject, body = call.args
        assert PAYLOAD not in subject
        assert PAYLOAD not in body
        assert ESCAPED in body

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


def _reply(client, ticket_id, headers, message):
    """Post a ticket reply with Resend mocked and a support inbox set; return the Resend mock."""
    with patch.object(settings, "ADMIN_EMAIL", "support@example.com"), \
            patch.object(settings, "EMAIL_BACKEND", "resend"), \
            patch("app.services.email._send_via_resend", return_value=True) as resend:
        res = client.post(f"/api/tickets/{ticket_id}/replies", json={"message": message}, headers=headers)
    assert res.status_code == 200
    return resend


def _open_ticket(client, auth_headers):
    """Open a ticket as the lab admin and return its id."""
    res = client.post("/api/tickets/", json={"subject": "Scanner <issue>", "message": "It beeps"},
                      headers=auth_headers)
    assert res.status_code == 200
    return res.json()["id"]


def _set_status(db, ticket_id, status):
    """Put a ticket straight into a status, as the team would."""
    from uuid import UUID
    from app.models.models import SupportTicket
    ticket = db.get(SupportTicket, UUID(ticket_id))
    ticket.status = status
    db.commit()


def test_team_reply_emails_ticket_opener(client, auth_headers, super_token, admin_user, lab):
    ticket_id = _open_ticket(client, auth_headers)

    resend = _reply(client, ticket_id, {"Authorization": f"Bearer {super_token}"}, "Try <b>this</b>")

    resend.assert_called_once()
    to, subject, body = resend.call_args.args
    assert to == admin_user.email
    # Subjects are plain text; only the body is escaped.
    assert subject == "LabAid support replied: Scanner <issue>"
    assert "Try &lt;b&gt;this&lt;/b&gt;" in body
    assert "Scanner &lt;issue&gt;" in body
    assert "/tickets" in body


def test_team_reply_skips_deactivated_opener(client, db, auth_headers, super_token, admin_user, lab):
    ticket_id = _open_ticket(client, auth_headers)
    admin_user.is_active = False
    db.commit()

    resend = _reply(client, ticket_id, {"Authorization": f"Bearer {super_token}"}, "Fixed")

    resend.assert_not_called()


def test_lab_reply_alerts_support_inbox_not_opener(client, auth_headers, lab):
    ticket_id = _open_ticket(client, auth_headers)

    resend = _reply(client, ticket_id, auth_headers, "Still beeping")

    resend.assert_called_once()
    assert resend.call_args.args[0] == "support@example.com"


def test_lab_reply_reopens_finished_ticket(client, db, auth_headers, lab):
    from app.models.models import TicketStatus
    for finished in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        ticket_id = _open_ticket(client, auth_headers)
        _set_status(db, ticket_id, finished)

        _reply(client, ticket_id, auth_headers, "It's back")

        res = client.get(f"/api/tickets/{ticket_id}", headers=auth_headers)
        assert res.json()["status"] == "open"


def test_lab_reply_keeps_in_progress_status(client, db, auth_headers, lab):
    from app.models.models import TicketStatus
    ticket_id = _open_ticket(client, auth_headers)
    _set_status(db, ticket_id, TicketStatus.IN_PROGRESS)

    _reply(client, ticket_id, auth_headers, "More detail")

    assert client.get(f"/api/tickets/{ticket_id}", headers=auth_headers).json()["status"] == "in_progress"


def test_team_reply_does_not_reopen(client, db, auth_headers, super_token, lab):
    from app.models.models import TicketStatus
    ticket_id = _open_ticket(client, auth_headers)
    _set_status(db, ticket_id, TicketStatus.RESOLVED)

    _reply(client, ticket_id, {"Authorization": f"Bearer {super_token}"}, "Closing note")

    assert client.get(f"/api/tickets/{ticket_id}", headers=auth_headers).json()["status"] == "resolved"


def _status_rows(db, ticket_id):
    """Audit rows for one ticket's status changes, oldest first."""
    from uuid import UUID
    from app.models.models import AuditLog
    return (db.query(AuditLog)
            .filter(AuditLog.entity_id == UUID(ticket_id), AuditLog.action == "ticket.status_changed")
            .order_by(AuditLog.created_at).all())


def test_team_status_change_is_audited_as_support(client, db, auth_headers, super_token, lab):
    import json
    ticket_id = _open_ticket(client, auth_headers)

    res = client.patch(f"/api/tickets/{ticket_id}/status", json={"status": "resolved"},
                       headers={"Authorization": f"Bearer {super_token}"})
    assert res.status_code == 200

    rows = _status_rows(db, ticket_id)
    assert len(rows) == 1
    assert rows[0].lab_id == lab.id
    assert rows[0].is_support_action is True
    assert json.loads(rows[0].before_state)["status"] == "open"
    assert json.loads(rows[0].after_state)["status"] == "resolved"


def test_reopen_by_lab_reply_is_audited(client, db, auth_headers, admin_user, lab):
    import json
    from app.models.models import TicketStatus
    ticket_id = _open_ticket(client, auth_headers)
    _set_status(db, ticket_id, TicketStatus.RESOLVED)

    _reply(client, ticket_id, auth_headers, "It's back")

    rows = _status_rows(db, ticket_id)
    assert len(rows) == 1
    assert rows[0].user_id == admin_user.id
    assert rows[0].is_support_action is False
    assert json.loads(rows[0].after_state)["status"] == "open"
    assert "Reopened" in rows[0].note


def test_unchanged_status_writes_no_audit_row(client, db, auth_headers, lab):
    ticket_id = _open_ticket(client, auth_headers)

    res = client.patch(f"/api/tickets/{ticket_id}/status", json={"status": "open"}, headers=auth_headers)
    assert res.status_code == 200

    assert _status_rows(db, ticket_id) == []


def test_ticket_status_change_is_in_admin_activity_report():
    from app.services.report_service import ACTION_LABELS, ADMIN_ACTIONS
    assert "ticket.status_changed" in ADMIN_ACTIONS
    assert "ticket.status_changed" in ACTION_LABELS

"""Support tickets between a lab and the LabAid team.

Supervisors and admins open tickets and reply; the LabAid team (super admin) sees every
lab's tickets and is the only one who can resolve or close them. Each new ticket and reply
alerts the team's support inbox, and each team reply emails the person who opened the ticket.
A lab reply on a resolved or closed ticket reopens it. Every status change is written to the
lab's audit log (marked as support when the LabAid team makes it). Demo labs can't file tickets, since
visitors there aren't customers.
"""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import Lab, SupportTicket, TicketReply, TicketStatus, User, UserRole

_DEMO_BLOCKED = "This action is not available in demo mode."
from app.schemas.schemas import (
    TicketCreate,
    TicketOut,
    TicketReplyCreate,
    TicketReplyOut,
    TicketUpdateStatus,
)
from app.services.audit import log_audit
from app.services.email import notify_new_ticket, notify_ticket_reply, send_ticket_answered_email

router = APIRouter(prefix="/api/tickets", tags=["tickets"])


def _ticket_to_out(ticket: SupportTicket) -> TicketOut:
    """API form of a ticket with the creator's and lab's names and its replies."""
    return TicketOut(
        id=ticket.id,
        lab_id=ticket.lab_id,
        user_id=ticket.user_id,
        user_name=ticket.creator.full_name,
        lab_name=ticket.lab.name,
        subject=ticket.subject,
        message=ticket.message,
        status=ticket.status,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        replies=[
            TicketReplyOut(
                id=r.id,
                ticket_id=r.ticket_id,
                user_id=r.user_id,
                user_name=r.author.full_name,
                message=r.message,
                created_at=r.created_at,
            )
            for r in ticket.replies
        ],
    )


def _change_status(db: Session, ticket: SupportTicket, status: TicketStatus, user: User, note: str | None = None) -> None:
    """Move a ticket to a new status and record it in the lab's audit log, so the lab can see
    when its tickets were resolved or reopened and by whom. No-op when the status is unchanged.
    """
    if ticket.status == status:
        return
    before = ticket.status
    ticket.status = status
    log_audit(
        db,
        lab_id=ticket.lab_id,
        user_id=user.id,
        action="ticket.status_changed",
        entity_type="support_ticket",
        entity_id=ticket.id,
        before_state={"status": before.value, "subject": ticket.subject},
        after_state={"status": status.value, "subject": ticket.subject},
        note=note,
    )


@router.post("/", response_model=TicketOut)
def create_ticket(
    body: TicketCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
    ),
):
    """Open a support ticket and alert the support inbox in the background. Refused in demo labs."""
    if not current_user.lab_id and current_user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(status_code=400, detail="User has no lab")

    # Block demo labs from creating tickets
    if current_user.lab_id:
        lab = db.query(Lab).filter(Lab.id == current_user.lab_id).first()
        if lab and lab.is_demo:
            raise HTTPException(status_code=403, detail=_DEMO_BLOCKED)

    lab_id = current_user.lab_id
    if current_user.role == UserRole.SUPER_ADMIN and not lab_id:
        raise HTTPException(status_code=400, detail="Super admin must have a lab context to create tickets")

    ticket = SupportTicket(
        lab_id=lab_id,
        user_id=current_user.id,
        subject=body.subject.strip(),
        message=body.message.strip(),
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    if current_user.role != UserRole.SUPER_ADMIN:
        background_tasks.add_task(
            notify_new_ticket,
            ticket.lab.name,
            current_user.full_name,
            ticket.subject,
            ticket.message,
        )

    return _ticket_to_out(ticket)


@router.get("/", response_model=list[TicketOut])
def list_tickets(
    lab_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
    ),
):
    """Tickets newest first: the user's own lab, or for the super admin every lab (optionally one)."""
    q = db.query(SupportTicket)

    if current_user.role == UserRole.SUPER_ADMIN:
        if lab_id:
            q = q.filter(SupportTicket.lab_id == lab_id)
    else:
        q = q.filter(SupportTicket.lab_id == current_user.lab_id)

    tickets = q.order_by(SupportTicket.created_at.desc()).all()
    return [_ticket_to_out(t) for t in tickets]


@router.get("/{ticket_id}", response_model=TicketOut)
def get_ticket(
    ticket_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
    ),
):
    """One ticket with its replies, from the user's own lab unless they are the super admin."""
    q = db.query(SupportTicket).filter(SupportTicket.id == ticket_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(SupportTicket.lab_id == current_user.lab_id)
    ticket = q.first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return _ticket_to_out(ticket)


@router.post("/{ticket_id}/replies", response_model=TicketReplyOut)
def add_reply(
    ticket_id: UUID,
    body: TicketReplyCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
    ),
):
    """Reply on a ticket. A lab reply alerts the support inbox and reopens a finished ticket;
    a LabAid reply emails the person who opened it. Emails go out in the background.
    """
    q = db.query(SupportTicket).filter(SupportTicket.id == ticket_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(SupportTicket.lab_id == current_user.lab_id)
    ticket = q.first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    reply = TicketReply(
        ticket_id=ticket.id,
        user_id=current_user.id,
        message=body.message.strip(),
    )
    db.add(reply)
    is_team_reply = current_user.role == UserRole.SUPER_ADMIN
    # A lab writing back on a finished ticket means the problem isn't solved, so put it back
    # in the team's "Needs reply" list instead of leaving it hidden under Resolved.
    if not is_team_reply and ticket.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        _change_status(db, ticket, TicketStatus.OPEN, current_user, note="Reopened by a reply from the lab")
    db.commit()
    db.refresh(reply)

    if is_team_reply:
        creator = ticket.creator
        if creator.is_active and creator.id != current_user.id:
            background_tasks.add_task(
                send_ticket_answered_email,
                creator.email,
                creator.full_name,
                ticket.subject,
                reply.message,
            )
    else:
        background_tasks.add_task(
            notify_ticket_reply,
            ticket.lab.name,
            current_user.full_name,
            ticket.subject,
            reply.message,
        )

    return TicketReplyOut(
        id=reply.id,
        ticket_id=reply.ticket_id,
        user_id=reply.user_id,
        user_name=current_user.full_name,
        message=reply.message,
        created_at=reply.created_at,
    )


@router.patch("/{ticket_id}/status", response_model=TicketOut)
def update_ticket_status(
    ticket_id: UUID,
    body: TicketUpdateStatus,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
    ),
):
    """Change a ticket's status. Only the LabAid team can resolve or close; a lab admin or supervisor can reopen."""
    q = db.query(SupportTicket).filter(SupportTicket.id == ticket_id)
    if current_user.role != UserRole.SUPER_ADMIN:
        q = q.filter(SupportTicket.lab_id == current_user.lab_id)
    ticket = q.first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    # Only super_admin can close/resolve; creator can reopen
    if body.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        if current_user.role != UserRole.SUPER_ADMIN:
            raise HTTPException(status_code=403, detail="Only platform admins can resolve or close tickets")

    _change_status(db, ticket, body.status, current_user)
    db.commit()
    db.refresh(ticket)
    return _ticket_to_out(ticket)

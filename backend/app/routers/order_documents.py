"""Order documents: packing slips, invoices, certificates of analysis and quotes kept with an order.

Anyone in the lab can view them. Anyone who can receive orders can upload,
since the person unpacking the box holds the packing slip. Only the uploader
or a supervisor can delete, and deleting only flags the row. Files go to
object storage under ``{lab_id}/orders/{order_id}/{document_id}_{name}``, or
to ``uploads/`` when object storage isn't configured (local development).
"""

import hashlib
import io
import logging
import os
import uuid as uuid_mod
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session
from starlette.responses import FileResponse, RedirectResponse

from app.core.config import settings
from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import ReagentOrderDocument, User, UserRole
from app.routers.auth import limiter
from app.routers.documents import (
    ALLOWED_EXTENSIONS,
    ALLOWED_MIME_TYPES,
    MAX_UPLOAD_BYTES,
    UPLOAD_DIR,
    _normalize_content_type,
)
from app.schemas.schemas import ReagentOrderDocumentOut
from app.services import order_service
from app.services.audit import is_support, log_audit
from app.services.object_storage import object_storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/orders", tags=["orders"])

DocType = Literal["packing_slip", "invoice", "coa", "quote", "other"]
DOC_TYPE_LABELS = {
    "packing_slip": "Packing slip",
    "invoice": "Invoice",
    "coa": "Certificate of analysis",
    "quote": "Quote",
    "other": "Document",
}
_WRITERS = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)


def _lab_id(user: User) -> UUID:
    """The caller's lab. A super admin who isn't supporting a lab has none, so order
    documents can't be reached without picking a lab first.
    """
    if not user.lab_id:
        raise HTTPException(status_code=400, detail="Select a lab to manage its orders")
    return user.lab_id


def _out(doc: ReagentOrderDocument, names: dict[UUID, str]) -> ReagentOrderDocumentOut:
    """The response for one document, with the uploader's name filled in from `names`."""
    return ReagentOrderDocumentOut(
        id=doc.id,
        order_id=doc.order_id,
        doc_type=doc.doc_type,
        file_name=doc.file_name,
        file_size=doc.file_size,
        content_type=doc.content_type,
        user_id=doc.user_id,
        uploaded_by_name=names.get(doc.user_id),
        created_at=doc.created_at,
    )


def _get_document(db: Session, lab_id: UUID, document_id: UUID) -> ReagentOrderDocument:
    """A document in the lab that hasn't been deleted, or 404, so another lab's document id
    reveals nothing.
    """
    doc = (
        db.query(ReagentOrderDocument)
        .filter(
            ReagentOrderDocument.id == document_id,
            ReagentOrderDocument.lab_id == lab_id,
            ReagentOrderDocument.is_deleted.is_(False),
        )
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/{order_id}/documents", response_model=list[ReagentOrderDocumentOut])
def list_order_documents(
    order_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List an order's documents, oldest first, with who uploaded each, for anyone in the lab."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    docs = (
        db.query(ReagentOrderDocument)
        .filter(
            ReagentOrderDocument.order_id == order.id,
            ReagentOrderDocument.lab_id == order.lab_id,
            ReagentOrderDocument.is_deleted.is_(False),
        )
        .order_by(ReagentOrderDocument.created_at)
        .all()
    )
    user_ids = {d.user_id for d in docs}
    names = {u.id: u.full_name for u in db.query(User).filter(User.id.in_(user_ids))} if user_ids else {}
    return [_out(d, names) for d in docs]


@router.post("/{order_id}/documents", response_model=ReagentOrderDocumentOut)
@limiter.limit("20/minute")
def upload_order_document(
    request: Request,
    order_id: UUID,
    file: UploadFile = File(...),
    doc_type: DocType = Form("other"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Store a file with an order, recording its SHA-256 checksum. Audited on the order."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)

    ext = os.path.splitext(file.filename or "")[1].lower()
    mime_ok = not file.content_type or file.content_type in ALLOWED_MIME_TYPES
    if not mime_ok and ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"File type '{file.content_type}' is not allowed")
    file_bytes = file.file.read()
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail=f"File exceeds {settings.MAX_UPLOAD_SIZE_MB}MB limit")

    doc_id = uuid_mod.uuid4()
    mime = _normalize_content_type(file.filename, file.content_type)
    safe_filename = os.path.basename(file.filename or "upload")
    if object_storage.enabled:
        stored_path = f"{order.lab_id}/orders/{order.id}/{doc_id}_{safe_filename}"
        try:
            object_storage.upload(
                stored_path, io.BytesIO(file_bytes), content_type=mime,
                tags={"storage-class": "hot", "lab-active": "true"},
            )
        except Exception:
            logger.exception("Failed to upload order document to object storage: %s", stored_path)
            raise HTTPException(status_code=502, detail="File upload failed. Please try again.")
    else:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        stored_path = os.path.join(UPLOAD_DIR, f"order_{order.id}_{doc_id}_{safe_filename}")
        with open(stored_path, "wb") as buffer:
            buffer.write(file_bytes)

    doc = ReagentOrderDocument(
        id=doc_id,
        order_id=order.id,
        lab_id=order.lab_id,
        user_id=current_user.id,
        doc_type=doc_type,
        file_path=stored_path,
        file_name=safe_filename,
        file_size=len(file_bytes),
        content_type=mime,
        checksum_sha256=hashlib.sha256(file_bytes).hexdigest(),
    )
    db.add(doc)
    db.flush()
    log_audit(
        db,
        lab_id=order.lab_id,
        user_id=current_user.id,
        action="reagent_order.document_uploaded",
        entity_type="reagent_order",
        entity_id=order.id,
        after_state={"document_id": str(doc.id), "file_name": safe_filename, "doc_type": doc_type},
        note=f"{DOC_TYPE_LABELS[doc_type]} uploaded: {safe_filename}",
        is_support_action=is_support(current_user),
    )
    db.commit()
    db.refresh(doc)
    return _out(doc, {current_user.id: current_user.full_name})


@router.get("/documents/{document_id}")
def download_order_document(
    document_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Open a document: a five-minute presigned link for object storage, or the local file."""
    doc = _get_document(db, _lab_id(current_user), document_id)
    content_type = _normalize_content_type(doc.file_name, doc.content_type)
    if object_storage.enabled and not doc.file_path.startswith(UPLOAD_DIR):
        try:
            url = object_storage.presign_download(
                doc.file_path, doc.file_name, expires=300, response_content_type=content_type,
            )
        except Exception:
            logger.exception("Failed to presign order document %s", doc.file_path)
            raise HTTPException(status_code=502, detail="Document download is temporarily unavailable")
        return RedirectResponse(url=url, status_code=307)
    if os.path.exists(doc.file_path):
        return FileResponse(
            path=doc.file_path, filename=doc.file_name, media_type=content_type, content_disposition_type="inline",
        )
    raise HTTPException(status_code=404, detail="File not found")


@router.delete("/documents/{document_id}")
def delete_order_document(
    document_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Flag a document as deleted. The file stays in storage."""
    doc = _get_document(db, _lab_id(current_user), document_id)
    if doc.user_id != current_user.id and not order_service.is_approver(current_user):
        raise HTTPException(status_code=403, detail="Only the person who uploaded this or a supervisor can delete it")
    doc.is_deleted = True
    doc.deleted_at = sa_func.now()
    doc.deleted_by = current_user.id
    log_audit(
        db,
        lab_id=doc.lab_id,
        user_id=current_user.id,
        action="reagent_order.document_deleted",
        entity_type="reagent_order",
        entity_id=doc.order_id,
        before_state={"document_id": str(doc.id), "file_name": doc.file_name, "doc_type": doc.doc_type},
        note=f"Deleted: {doc.file_name}",
        is_support_action=is_support(current_user),
    )
    db.commit()
    return {"detail": "Document deleted"}

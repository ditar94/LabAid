/** Super admins page: the people who run LabAid itself, with invites, deactivation and a change history. */

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import api from "../api/client";
import type { SuperAdmin, SuperAdminHistoryEntry } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { Modal } from "../components/Modal";
import TableSkeleton from "../components/TableSkeleton";
import { formatDate, formatDateTime } from "../utils/format";

/** Readable text for each history action the API records. */
const HISTORY_LABEL: Record<string, string> = {
  "super_admin.invited": "Invited",
  "super_admin.invite_resent": "Invite resent",
  "super_admin.deactivated": "Deactivated",
  "super_admin.reactivated": "Reactivated",
};

/** Result of the last invite or resend, shown in a banner above the list. */
interface InviteNotice {
  email: string;
  sent: boolean;
  link?: string;
}

/**
 * Only super admins see this page. Another super admin can see and support every lab, so
 * adding one is a deliberate invite of a fresh account, never a promotion of a lab user.
 */
export default function SuperAdminsPage() {
  const { user } = useAuth();
  if (user?.role !== "super_admin") {
    return (
      <div>
        <div className="page-header">
          <h1>Super Admins</h1>
        </div>
        <p className="empty">This page is only available to LabAid super admins.</p>
      </div>
    );
  }
  return <SuperAdminsContent currentUserId={user.id} />;
}

/** The list, invite form, deactivate prompt and history for a signed-in super admin. */
function SuperAdminsContent({ currentUserId }: { currentUserId: string }) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const { data: admins = [], isLoading } = useQuery<SuperAdmin[]>({
    queryKey: ["super-admins"],
    queryFn: () => api.get("/admin/super-admins").then((r) => r.data),
  });
  const { data: history = [] } = useQuery<SuperAdminHistoryEntry[]>({
    queryKey: ["super-admins", "history"],
    queryFn: () => api.get("/admin/super-admins/history").then((r) => r.data),
  });
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ full_name: "", email: "" });
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState<InviteNotice | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deactivatePrompt, setDeactivatePrompt] = useState<SuperAdmin | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);

  const refresh = () => queryClient.invalidateQueries({ queryKey: ["super-admins"] });

  /** Show the email result of an invite or resend, including the dev-only link. */
  const showNotice = (data: SuperAdmin) =>
    setNotice({ email: data.email, sent: !!data.invite_sent, link: data.set_password_link || undefined });

  const handleInvite = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setSubmitting(true);
    try {
      const res = await api.post<SuperAdmin>("/admin/super-admins", form);
      showNotice(res.data);
      setForm({ full_name: "", email: "" });
      setShowForm(false);
      refresh();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to send the invite");
    } finally {
      setSubmitting(false);
    }
  };

  const handleResend = async (admin: SuperAdmin) => {
    setError(null);
    setNotice(null);
    setBusyId(admin.id);
    try {
      const res = await api.post<SuperAdmin>(`/admin/super-admins/${admin.id}/resend-invite`);
      showNotice(res.data);
      refresh();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to resend the invite");
    } finally {
      setBusyId(null);
    }
  };

  const setActive = async (admin: SuperAdmin, isActive: boolean) => {
    setError(null);
    setBusyId(admin.id);
    try {
      await api.patch(`/admin/super-admins/${admin.id}`, { is_active: isActive });
      addToast(`${admin.full_name} ${isActive ? "reactivated" : "deactivated"}`, "success");
      setDeactivatePrompt(null);
      refresh();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to update the account");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <div className="page-header">
        <h1>Super Admins</h1>
        <div className="filters">
          <button className="btn-chip btn-chip-primary" onClick={() => setShowForm(!showForm)}>
            {showForm ? "Cancel" : "+ Invite Super Admin"}
          </button>
        </div>
      </div>
      <p className="page-desc">
        Super admins can see and support every lab on LabAid. Invite only people you trust with all customer data.
      </p>

      {notice && (
        <div className="temp-password-banner">
          {notice.sent
            ? <>Invite email sent to <strong>{notice.email}</strong>. The link works for 24 hours.</>
            : <>The invite email to <strong>{notice.email}</strong> failed to send. Use "Resend Invite" to try again.</>}
          {notice.link && (
            <>
              {" "}Dev link:{" "}
              <a href={notice.link} target="_blank" rel="noopener noreferrer" className="mono">
                {notice.link}
              </a>
            </>
          )}
        </div>
      )}

      {error && <p className="error">{error}</p>}

      {showForm && (
        <form className="inline-form" onSubmit={handleInvite}>
          <input
            aria-label="Full name"
            placeholder="Full Name"
            value={form.full_name}
            onChange={(e) => setForm({ ...form, full_name: e.target.value })}
            required
          />
          <input
            type="email"
            aria-label="Email"
            placeholder="Email"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
            required
          />
          <button type="submit" disabled={submitting}>
            {submitting ? "Sending..." : "Send Invite"}
          </button>
        </form>
      )}

      {isLoading ? (
        <TableSkeleton rows={2} cols={4} />
      ) : (
        <div className="table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {admins.map((a) => {
                const isMe = a.id === currentUserId;
                return (
                  <tr key={a.id} className={a.is_active ? undefined : "row-inactive"}>
                    <td data-label="Name">
                      {a.full_name}
                      {isMe && <span className="badge badge-blue" style={{ marginLeft: "var(--space-sm)" }}>You</span>}
                    </td>
                    <td data-label="Email">{a.email}</td>
                    <td data-label="Status">
                      {!a.is_active ? (
                        <span className="badge badge-red">Deactivated</span>
                      ) : a.invite_pending ? (
                        <span className="badge badge-yellow" title={`Link expires ${formatDateTime(a.invite_expires_at)}`}>
                          Invite pending
                        </span>
                      ) : (
                        <span className="badge badge-green">Active</span>
                      )}
                    </td>
                    <td className="action-btns" data-label="Actions">
                      {a.is_active && a.invite_pending && (
                        <button
                          className="btn-sm btn-secondary"
                          onClick={() => handleResend(a)}
                          disabled={busyId === a.id}
                        >
                          Resend Invite
                        </button>
                      )}
                      {!isMe && a.is_active && (
                        <button className="btn-sm btn-danger" onClick={() => setDeactivatePrompt(a)}>
                          Deactivate
                        </button>
                      )}
                      {!a.is_active && (
                        <button
                          className="btn-sm btn-success"
                          onClick={() => setActive(a, true)}
                          disabled={busyId === a.id}
                        >
                          Reactivate
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {history.length > 0 && (
        <div style={{ marginTop: "1.5rem" }}>
          <button
            className="btn-sm btn-secondary"
            onClick={() => setShowHistory(!showHistory)}
            style={{ display: "flex", alignItems: "center", gap: 4 }}
          >
            {showHistory ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            History ({history.length})
          </button>
          {showHistory && (
            <div className="table-scroll mobile-cards" style={{ marginTop: "0.5rem" }}>
              <table>
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Change</th>
                    <th>Person</th>
                    <th>By</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((h) => (
                    <tr key={h.id}>
                      <td data-label="Date">{formatDate(h.created_at)}</td>
                      <td data-label="Change">{HISTORY_LABEL[h.action] ?? h.action}</td>
                      <td data-label="Person">{h.target_name}</td>
                      <td data-label="By">{h.actor_name}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {deactivatePrompt && (
        <Modal onClose={() => setDeactivatePrompt(null)} ariaLabel="Deactivate super admin">
          <div className="modal-content">
            <h2>Deactivate {deactivatePrompt.full_name}?</h2>
            <p className="page-desc">
              They will be signed out and lose access to LabAid at once. You can reactivate them at any time.
            </p>
            <div className="action-btns" style={{ marginTop: "var(--space-lg)" }}>
              <button
                className="btn-danger"
                onClick={() => setActive(deactivatePrompt, false)}
                disabled={busyId === deactivatePrompt.id}
              >
                {busyId === deactivatePrompt.id ? "Deactivating..." : "Deactivate"}
              </button>
              <button className="btn-secondary" onClick={() => setDeactivatePrompt(null)}>Cancel</button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}

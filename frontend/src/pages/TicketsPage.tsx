/**
 * Help page: the user guide, how to reach LabAid support, and support tickets between the lab
 * and LabAid support. Lab admins can also turn support access to their lab's data on or off here.
 */

import { Fragment, useMemo, useState, type FormEvent } from "react";
import { Search, ChevronDown, BookOpen, Mail } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { SupportTicket, TicketStatus } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { formatDate, formatDateTime } from "../utils/format";
import ToggleSwitch from "../components/ToggleSwitch";
import { GUIDE_CONTENT, type RoleBadge } from "../data/guideContent";
import EmptyState from "../components/EmptyState";
import { FilterChips, ListSearch } from "../components/ListTools";

const STATUS_BADGE: Record<TicketStatus, string> = {
  open: "badge-yellow",
  in_progress: "badge-blue",
  resolved: "badge-green",
  closed: "",
};

const STATUS_LABEL: Record<TicketStatus, string> = {
  open: "Open",
  in_progress: "In Progress",
  resolved: "Resolved",
  closed: "Closed",
};

const TICKET_PAGE_SIZE = 25;
const SUPPORT_EMAIL = "support@labaid.io";
const UNRESOLVED: TicketStatus[] = ["open", "in_progress"];

const ROLE_BADGE_CLASS: Record<RoleBadge, string> = {
  admin: "badge-yellow",
  supervisor: "badge-blue",
};

const ROLE_BADGE_LABEL: Record<RoleBadge, string> = {
  admin: "Admin",
  supervisor: "Supervisor+",
};

/** Render guide article body with proper formatting for numbered steps, bullets, and section headers */
function renderBody(text: string) {
  const lines = text.split("\n");
  const elements: React.ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Blank line → spacer
    if (line.trim() === "") {
      i++;
      continue;
    }

    // Numbered list: collect consecutive numbered lines
    if (/^\d+\.\s/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s/.test(lines[i])) {
        items.push(lines[i].replace(/^\d+\.\s/, ""));
        i++;
        // Collect continuation lines (indented sub-items like "   • ...")
        while (i < lines.length && /^\s{2,}/.test(lines[i]) && lines[i].trim() !== "") {
          items[items.length - 1] += "\n" + lines[i];
          i++;
        }
      }
      elements.push(
        <ol key={key++} className="guide-ol">
          {items.map((item, j) => (
            <li key={j}>{renderInline(item)}</li>
          ))}
        </ol>
      );
      continue;
    }

    // Bullet list: collect consecutive bullet lines (• or -)
    if (/^[•\-]\s/.test(line.trim())) {
      const items: string[] = [];
      while (i < lines.length && /^[•\-]\s/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[•\-]\s/, ""));
        i++;
      }
      elements.push(
        <ul key={key++} className="guide-ul">
          {items.map((item, j) => (
            <li key={j}>{renderInline(item)}</li>
          ))}
        </ul>
      );
      continue;
    }

    // Section-like header (line ending with colon, next line is list or blank)
    if (
      line.trim().endsWith(":") &&
      line.trim().length > 2 &&
      !line.trim().startsWith("•") &&
      !line.trim().startsWith("-") &&
      !/^\d+\./.test(line.trim())
    ) {
      elements.push(
        <p key={key++} className="guide-section-label">
          {line.trim()}
        </p>
      );
      i++;
      continue;
    }

    // Regular paragraph: collect consecutive non-special lines
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !/^\d+\.\s/.test(lines[i]) &&
      !/^[•\-]\s/.test(lines[i].trim())
    ) {
      // Stop if this line looks like a section header
      if (
        lines[i].trim().endsWith(":") &&
        lines[i].trim().length > 2 &&
        paraLines.length > 0
      ) {
        break;
      }
      paraLines.push(lines[i]);
      i++;
    }
    if (paraLines.length > 0) {
      elements.push(
        <p key={key++} className="guide-paragraph">
          {paraLines.map((text, j) => (
            <Fragment key={j}>
              {j > 0 && <br />}
              {text.trim()}
            </Fragment>
          ))}
        </p>
      );
    }
  }

  return elements;
}

/** Render inline text, converting sub-bullets within numbered items */
function renderInline(text: string): React.ReactNode {
  // If text has sub-bullets (indented • lines), split and render
  const parts = text.split("\n");
  if (parts.length === 1) return text;

  const main = parts[0];
  const subs = parts.slice(1).filter((p) => p.trim());

  if (subs.length === 0) return main;

  return (
    <>
      {main}
      <ul className="guide-ul guide-sub-ul">
        {subs.map((s, i) => (
          <li key={i}>{s.trim().replace(/^[•\-]\s/, "")}</li>
        ))}
      </ul>
    </>
  );
}

/**
 * Show the user guide to everyone, and to supervisors and admins the lab's support tickets:
 * open one, reply, and change its status.
 */
export default function TicketsPage() {
  const { user, labSettings, refreshUser } = useAuth();
  const [activeTab, setActiveTab] = useState<"guide" | "tickets">("guide");
  // Everyone gets the App Guide; support tickets are for supervisors and
  // admins, who speak for the lab.
  const canUseTickets = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";

  const queryClient = useQueryClient();
  // Ticket state
  const { data: tickets = [] } = useQuery<SupportTicket[]>({
    queryKey: ["tickets"],
    queryFn: () => api.get("/tickets/").then((r) => r.data),
    staleTime: 20_000,
    enabled: canUseTickets,
  });
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({ subject: "", message: "" });
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [replyText, setReplyText] = useState("");
  const [replyLoading, setReplyLoading] = useState(false);

  // Guide state
  const [guideSearch, setGuideSearch] = useState("");
  const [expandedCategory, setExpandedCategory] = useState<string | null>(null);
  const [expandedArticle, setExpandedArticle] = useState<string | null>(null);

  const isSuperAdmin = user?.role === "super_admin";
  const isAdmin = user?.role === "lab_admin" || isSuperAdmin;
  // Demo visitors aren't customers yet, so the server refuses their tickets; email still works.
  const isDemo = !!labSettings.is_demo;
  const canOpenTicket = canUseTickets && !isSuperAdmin && !isDemo;
  const { addToast } = useToast();

  // The super admin sees every lab's tickets, so start on the ones that
  // still need an answer. A lab sees only its own few and starts on all.
  const [ticketStatus, setTicketStatus] = useState(isSuperAdmin ? "unresolved" : "all");
  const [ticketSearch, setTicketSearch] = useState("");
  const [ticketsShown, setTicketsShown] = useState(TICKET_PAGE_SIZE);

  const searchedTickets = useMemo(() => {
    const q = ticketSearch.trim().toLowerCase();
    if (!q) return tickets;
    return tickets.filter((t) =>
      [t.subject, t.message, t.lab_name, t.user_name].some((f) => (f || "").toLowerCase().includes(q)));
  }, [tickets, ticketSearch]);
  const visibleTickets = searchedTickets.filter((t) =>
    ticketStatus === "all" ||
    (ticketStatus === "unresolved" ? UNRESOLVED.includes(t.status) : t.status === ticketStatus));
  const ticketChips = [
    { key: "unresolved", label: "Needs reply", count: searchedTickets.filter((t) => UNRESOLVED.includes(t.status)).length },
    { key: "all", label: "All", count: searchedTickets.length },
    ...(Object.keys(STATUS_LABEL) as TicketStatus[]).map((st) => ({
      key: st,
      label: STATUS_LABEL[st],
      count: searchedTickets.filter((t) => t.status === st).length,
    })),
  ];
  const selectTicketStatus = (key: string) => {
    setTicketStatus(key);
    setTicketsShown(TICKET_PAGE_SIZE);
  };


  // Guide search filtering
  const filteredContent = useMemo(() => {
    const q = guideSearch.trim().toLowerCase();
    if (!q) return GUIDE_CONTENT;
    return GUIDE_CONTENT.map((cat) => ({
      ...cat,
      articles: cat.articles.filter(
        (a) =>
          a.title.toLowerCase().includes(q) ||
          a.body.toLowerCase().includes(q)
      ),
    })).filter((cat) => cat.articles.length > 0);
  }, [guideSearch]);

  const isSearching = guideSearch.trim().length > 0;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await api.post("/tickets/", form);
      setForm({ subject: "", message: "" });
      setShowForm(false);
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
      addToast("Ticket sent. You'll get an email when LabAid replies.", "success");
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to create ticket");
    } finally {
      setLoading(false);
    }
  };

  const handleReply = async (ticketId: string) => {
    if (!replyText.trim()) return;
    setReplyLoading(true);
    try {
      await api.post(`/tickets/${ticketId}/replies`, { message: replyText.trim() });
      setReplyText("");
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
    } catch {
      addToast("Couldn't send your reply. Please try again.", "danger");
    } finally {
      setReplyLoading(false);
    }
  };

  const handleStatusChange = async (ticketId: string, status: TicketStatus) => {
    try {
      await api.patch(`/tickets/${ticketId}/status`, { status });
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
    } catch {
      // keep UI stable
    }
  };

  const toggleCategory = (catId: string) => {
    if (isSearching) return;
    setExpandedCategory((prev) => (prev === catId ? null : catId));
    setExpandedArticle(null);
  };

  const toggleArticle = (articleId: string) => {
    setExpandedArticle((prev) => (prev === articleId ? null : articleId));
  };

  return (
    <div>
      <div className="page-header">
        <h1>Support</h1>
        {activeTab === "tickets" && canOpenTicket && (
          <button className="btn-chip btn-chip-primary" onClick={() => setShowForm(!showForm)}>
            {showForm ? "Cancel" : "+ New Ticket"}
          </button>
        )}
      </div>

      {!isSuperAdmin && (
        <div className="support-contact">
          <Mail size={18} aria-hidden="true" />
          <p>
            {isDemo ? (
              <>Questions about LabAid? Email <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a>. Support tickets aren't available in the demo.</>
            ) : canUseTickets ? (
              <>Can't find it in the guide? Open a ticket on the Tickets tab, or email <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a>. We'll email you when we reply.</>
            ) : (
              <>Can't find it in the guide? Email <a href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a>, or ask a supervisor or lab admin to open a support ticket.</>
            )}
          </p>
        </div>
      )}

      {isAdmin && user?.lab_id && !isDemo && (
        <div className="setting-row" style={{ marginBottom: "var(--space-lg)" }}>
          <div className="setting-label">
            <div className="setting-title">Support access</div>
            <div className="setting-desc">Let LabAid support see your lab's data while helping you. Everything they do is marked "Support" in the audit log. Turn it off when you're done.</div>
          </div>
          <ToggleSwitch
            checked={labSettings.support_access_enabled ?? false}
            onChange={async () => {
              try {
                await api.patch(`/labs/${user.lab_id}/settings`, {
                  support_access_enabled: !(labSettings.support_access_enabled ?? false),
                });
                await refreshUser();
                addToast(
                  labSettings.support_access_enabled
                    ? "Support access disabled"
                    : "Support access enabled",
                  "success"
                );
              } catch {
                addToast("Failed to update support access setting", "danger");
              }
            }}
          />
        </div>
      )}

      {/* Tabs */}
      <div className="guide-tabs" role="tablist">
        <button
          className={`guide-tab-btn${activeTab === "guide" ? " active" : ""}`}
          role="tab"
          aria-selected={activeTab === "guide"}
          onClick={() => setActiveTab("guide")}
        >
          App Guide
        </button>
        {canUseTickets && !isDemo && (
          <button
            className={`guide-tab-btn${activeTab === "tickets" ? " active" : ""}`}
            role="tab"
            aria-selected={activeTab === "tickets"}
            onClick={() => setActiveTab("tickets")}
          >
            Tickets
          </button>
        )}
      </div>

      {/* Guide Tab */}
      {activeTab === "guide" && (
        <div className="guide-content">
          <div className="guide-search-wrapper">
            <Search size={16} className="guide-search-icon" />
            <input
              type="text"
              className="guide-search"
              placeholder="Search articles..."
              value={guideSearch}
              onChange={(e) => {
                setGuideSearch(e.target.value);
                setExpandedArticle(null);
              }}
            />
          </div>

          {filteredContent.length === 0 && (
            <EmptyState
              icon={BookOpen}
              title="No matching articles"
              description="Try a different search term."
            />
          )}

          {filteredContent.map((cat) => {
            const isCatOpen = isSearching || expandedCategory === cat.id;
            return (
              <div key={cat.id} className="guide-category">
                <button
                  className="guide-category-header"
                  onClick={() => toggleCategory(cat.id)}
                  aria-expanded={isCatOpen}
                >
                  <span className="guide-category-label">
                    {cat.title}
                    <span className="guide-category-count">
                      {cat.articles.length} {cat.articles.length === 1 ? "article" : "articles"}
                    </span>
                  </span>
                  <ChevronDown
                    size={18}
                    className={`guide-chevron${isCatOpen ? " open" : ""}`}
                  />
                </button>
                <div className={`dashboard-section-wrapper${isCatOpen ? " open" : ""}`}>
                  <div className="dashboard-section-inner">
                    <div className="guide-articles">
                      {cat.articles.map((article) => {
                        const isOpen = expandedArticle === article.id;
                        return (
                          <div
                            key={article.id}
                            className={`guide-article${isOpen ? " open" : ""}`}
                          >
                            <button
                              className="guide-article-header"
                              onClick={() => toggleArticle(article.id)}
                              aria-expanded={isOpen}
                            >
                              <span className="guide-article-title">
                                {article.title}
                                {article.role && (
                                  <span className={`badge ${ROLE_BADGE_CLASS[article.role]}`}>
                                    {ROLE_BADGE_LABEL[article.role]}
                                  </span>
                                )}
                              </span>
                              <ChevronDown
                                size={16}
                                className={`guide-chevron${isOpen ? " open" : ""}`}
                              />
                            </button>
                            <div className={`dashboard-section-wrapper${isOpen ? " open" : ""}`}>
                              <div className="dashboard-section-inner">
                                <div className="guide-article-body">
                                  {renderBody(article.body)}
                                </div>
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Tickets Tab */}
      {activeTab === "tickets" && (
        <div>
          {error && <p className="error">{error}</p>}

          {showForm && (
            <form className="inline-form" onSubmit={handleSubmit} style={{ flexDirection: "column", alignItems: "stretch" }}>
              <input
                placeholder="Subject"
                value={form.subject}
                onChange={(e) => setForm({ ...form, subject: e.target.value })}
                required
              />
              <textarea
                placeholder="Describe your issue..."
                value={form.message}
                onChange={(e) => setForm({ ...form, message: e.target.value })}
                rows={4}
                required
              />
              <button type="submit" disabled={loading} style={{ alignSelf: "flex-start" }}>
                {loading ? "Submitting..." : "Submit Ticket"}
              </button>
            </form>
          )}

          {tickets.length === 0 && !showForm && (
            <p className="empty">
              {canOpenTicket
                ? "No tickets yet. Click \"+ New Ticket\" to ask a question or report a problem."
                : "No tickets yet."}
            </p>
          )}

          {tickets.length > 0 && (
            <>
              <div className="list-tools">
                <ListSearch
                  value={ticketSearch}
                  onChange={setTicketSearch}
                  placeholder={isSuperAdmin ? "Search subject, lab or person..." : "Search tickets..."}
                  label="Search tickets"
                />
              </div>
              <FilterChips
                label="Filter tickets by status"
                selected={ticketStatus}
                onSelect={selectTicketStatus}
                chips={ticketChips}
              />
              {visibleTickets.length === 0 && (
                <p className="empty">No tickets match these filters.</p>
              )}
            </>
          )}

          <div className="ticket-list">
            {visibleTickets.slice(0, ticketsShown).map((ticket) => {
              const expanded = expandedId === ticket.id;
              return (
                <div
                  key={ticket.id}
                  className={`ticket-card ${expanded ? "expanded" : ""}`}
                  onClick={() => {
                    setExpandedId(expanded ? null : ticket.id);
                    setReplyText("");
                  }}
                >
                  <div className="ticket-header">
                    <div className="ticket-title">
                      <span className={`badge ${STATUS_BADGE[ticket.status]}`}>
                        {STATUS_LABEL[ticket.status]}
                      </span>
                      <strong>{ticket.subject}</strong>
                    </div>
                    <div className="ticket-meta">
                      {isSuperAdmin && <span className="ticket-lab">{ticket.lab_name}</span>}
                      <span>{ticket.user_name}</span>
                      <span>{formatDate(ticket.created_at)}</span>
                    </div>
                  </div>

                  {expanded && (
                    <div className="ticket-body" onClick={(e) => e.stopPropagation()}>
                      <p className="ticket-message">{ticket.message}</p>

                      {ticket.replies.length > 0 && (
                        <div className="ticket-replies">
                          {ticket.replies.map((r) => (
                            <div key={r.id} className="ticket-reply">
                              <div className="reply-meta">
                                <strong>{r.user_name}</strong>
                                <span>{formatDateTime(r.created_at)}</span>
                              </div>
                              <p>{r.message}</p>
                            </div>
                          ))}
                        </div>
                      )}

                      <div className="ticket-actions">
                        <div className="reply-form">
                          <textarea
                            placeholder="Write a reply..."
                            value={replyText}
                            onChange={(e) => setReplyText(e.target.value)}
                            rows={2}
                          />
                          <button
                            onClick={() => handleReply(ticket.id)}
                            disabled={replyLoading || !replyText.trim()}
                          >
                            {replyLoading ? "Sending..." : "Reply"}
                          </button>
                        </div>

                        {isSuperAdmin && ticket.status !== "closed" && (
                          <div className="status-actions">
                            {ticket.status === "open" && (
                              <button
                                className="btn-sm"
                                onClick={() => handleStatusChange(ticket.id, "in_progress")}
                              >
                                Mark In Progress
                              </button>
                            )}
                            {ticket.status !== "resolved" && (
                              <button
                                className="btn-sm btn-success"
                                onClick={() => handleStatusChange(ticket.id, "resolved")}
                              >
                                Resolve
                              </button>
                            )}
                            <button
                              className="btn-sm"
                              onClick={() => handleStatusChange(ticket.id, "closed")}
                            >
                              Close
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          {visibleTickets.length > ticketsShown && (
            <div className="list-tools-more">
              <button className="btn-secondary" onClick={() => setTicketsShown((n) => n + TICKET_PAGE_SIZE)}>
                Show more ({visibleTickets.length - ticketsShown} remaining)
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

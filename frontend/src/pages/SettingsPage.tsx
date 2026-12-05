/** Lab settings page: lab name, sites, QC and ordering rules, alerts, storage, supplies and data export. */

import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import api from "../api/client";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import ToggleSwitch from "../components/ToggleSwitch";
import { Building2, Download, Pencil, Shield } from "lucide-react";
import { downloadFile } from "../utils/download";
import { errorDetail } from "../utils/supplies";
import { MAX_SITES, SITE_YEARLY, usd } from "../utils/pricing";

const AuthProviderModal = lazy(() => import("../components/AuthProviderModal"));
const AddSiteModal = lazy(() => import("../components/AddSiteModal"));

interface SiteBilling {
  billing_status: string;
  billing_interval?: "year" | "month";
  collection_method: string | null;
  billed_with_lab_name?: string | null;
  extra_sites?: string[];
}

const DEFAULT_EXPIRY_WARN_DAYS = 30;

/** Lab-wide settings. Admin-only rows (rename, sites) are hidden for other roles and in demo labs. */
export default function SettingsPage() {
  const { user, labSettings, labName, refreshUser, switchLab } = useAuth();
  const { addToast } = useToast();
  const navigate = useNavigate();
  const [showSsoModal, setShowSsoModal] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [expiryDays, setExpiryDays] = useState(labSettings.expiry_warn_days ?? DEFAULT_EXPIRY_WARN_DAYS);
  const expiryTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [nameDraft, setNameDraft] = useState<string | null>(null);
  const [savingName, setSavingName] = useState(false);
  const [showAddSite, setShowAddSite] = useState(false);
  const canAddSites = user?.role === "lab_admin" && !labSettings.is_demo;
  const { data: siteBilling } = useQuery<SiteBilling>({
    queryKey: ["billing-status"],
    queryFn: () => api.get("/labs/billing/status").then((r) => r.data),
    enabled: canAddSites,
  });

  useEffect(() => {
    setExpiryDays(labSettings.expiry_warn_days ?? DEFAULT_EXPIRY_WARN_DAYS);
  }, [labSettings.expiry_warn_days]);

  const isAdmin = user?.role === "lab_admin" || user?.role === "super_admin";

  if (!isAdmin || !user?.lab_id) {
    return (
      <div>
        <div className="page-header">
          <h1>Settings</h1>
        </div>
        <p className="empty">Settings are only available to lab admins.</p>
      </div>
    );
  }

  const updateSetting = async (patch: Record<string, unknown>) => {
    try {
      await api.patch(`/labs/${user.lab_id}/settings`, patch);
      await refreshUser();
    } catch {
      addToast("Failed to update setting", "danger");
    }
  };

  const handleExpiryChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = parseInt(e.target.value, 10);
    if (!Number.isFinite(val) || val < 1) return;
    setExpiryDays(val);
    clearTimeout(expiryTimer.current);
    expiryTimer.current = setTimeout(() => {
      updateSetting({ expiry_warn_days: val });
    }, 500);
  };

  const handleRename = async (e: React.FormEvent) => {
    e.preventDefault();
    const name = nameDraft?.trim();
    if (!name) return;
    setSavingName(true);
    try {
      await api.patch(`/labs/${user.lab_id}/name`, { name });
      await refreshUser();
      setNameDraft(null);
      addToast("Lab renamed", "success");
    } catch (err) {
      addToast(errorDetail(err, "Could not rename the lab"), "danger");
    } finally {
      setSavingName(false);
    }
  };

  const handleExport = async () => {
    setExporting(true);
    try {
      await downloadFile("/labs/data-export", "LabAid-export.zip");
    } catch {
      addToast("The export could not be built. Please try again.", "danger");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <h1>Settings</h1>
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Lab name</div>
          {nameDraft === null ? (
            <div className="setting-desc">{labName}</div>
          ) : (
            <form className="lab-name-form" onSubmit={handleRename}>
              <input
                aria-label="Lab name"
                value={nameDraft}
                maxLength={200}
                autoFocus
                onChange={(e) => setNameDraft(e.target.value)}
              />
              <span className="lab-name-actions">
                <button type="submit" className="btn-chip btn-chip-primary" disabled={savingName || !nameDraft.trim()}>
                  {savingName ? "Saving…" : "Save"}
                </button>
                <button type="button" className="btn-chip btn-chip-secondary" onClick={() => setNameDraft(null)} disabled={savingName}>
                  Cancel
                </button>
              </span>
            </form>
          )}
        </div>
        {nameDraft === null && !labSettings.is_demo && (
          <button className="btn-chip btn-chip-primary" onClick={() => setNameDraft(labName || "")}>
            <Pencil size={14} style={{ verticalAlign: -2, marginRight: 4 }} />
            Rename
          </button>
        )}
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Sealed counts only</div>
          <div className="setting-desc">Skip opened/depleted vial tracking — only count sealed inventory</div>
        </div>
        <ToggleSwitch
          checked={labSettings.sealed_counts_only ?? false}
          onChange={() => updateSetting({
            sealed_counts_only: !(labSettings.sealed_counts_only ?? false),
          })}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">QC document required</div>
          <div className="setting-desc">Require a QC document upload before a lot can be approved</div>
        </div>
        <ToggleSwitch
          checked={labSettings.qc_doc_required ?? false}
          onChange={() => updateSetting({
            qc_doc_required: !(labSettings.qc_doc_required ?? false),
          })}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Order approval</div>
          <div className="setting-desc">Require a supervisor to approve reagent orders requested by techs</div>
        </div>
        <ToggleSwitch
          checked={labSettings.order_approval_required ?? true}
          onChange={() => updateSetting({
            order_approval_required: !(labSettings.order_approval_required ?? true),
          })}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Flag low stock for ordering</div>
          <div className="setting-desc">When a reagent drops below its Low Stock Amount, add an order request on the Orders page and email supervisors</div>
        </div>
        <ToggleSwitch
          checked={labSettings.flag_low_stock ?? true}
          onChange={() => updateSetting({
            flag_low_stock: !(labSettings.flag_low_stock ?? true),
          })}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Expiry warning</div>
          <div className="setting-desc">Days before expiration to flag lots as expiring soon</div>
        </div>
        <input
          type="number"
          min={1}
          max={365}
          aria-label="Expiry warning days"
          className="stability-input"
          value={expiryDays}
          onChange={handleExpiryChange}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Daily alert email</div>
          <div className="setting-desc">Each morning, email supervisors and admins the lots that entered the expiry warning window or are waiting for QC. Each lot is listed once.</div>
        </div>
        <ToggleSwitch
          checked={labSettings.daily_alert_email ?? true}
          onChange={() => updateSetting({
            daily_alert_email: !(labSettings.daily_alert_email ?? true),
          })}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Monthly spend email</div>
          <div className="setting-desc">At the start of each month, email lab admins what the lab spent on orders the month before, by vendor and category.</div>
        </div>
        <ToggleSwitch
          checked={labSettings.monthly_spend_email ?? true}
          onChange={() => updateSetting({
            monthly_spend_email: !(labSettings.monthly_spend_email ?? true),
          })}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Storage tracking</div>
          <div className="setting-desc">Track physical storage locations with grids and containers</div>
        </div>
        <ToggleSwitch
          checked={labSettings.storage_enabled !== false}
          onChange={async () => {
            const enabling = labSettings.storage_enabled === false;
            await updateSetting({ storage_enabled: enabling });
            addToast(
              enabling ? "Storage tracking enabled" : "Storage tracking disabled",
              "success"
            );
          }}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Supplies</div>
          <div className="setting-desc">Track gloves, tips, buffers and other stock that isn't a reagent</div>
        </div>
        <ToggleSwitch
          checked={labSettings.supplies_enabled !== false}
          onChange={async () => {
            const enabling = labSettings.supplies_enabled === false;
            await updateSetting({ supplies_enabled: enabling });
            addToast(enabling ? "Supplies enabled" : "Supplies disabled", "success");
          }}
        />
      </div>

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Cocktail tracking</div>
          <div className="setting-desc">Enable cocktail recipe management and lot preparation</div>
        </div>
        <ToggleSwitch
          checked={labSettings.cocktails_enabled === true}
          onChange={async () => {
            const enabling = labSettings.cocktails_enabled !== true;
            await updateSetting({ cocktails_enabled: enabling });
            addToast(
              enabling ? "Cocktail tracking enabled" : "Cocktail tracking disabled",
              "success"
            );
          }}
        />
      </div>

      {labSettings.sso_enabled === true ? (
        <>
          <div className="setting-row">
            <div className="setting-label">
              <div className="setting-title">
                <Shield size={16} style={{ verticalAlign: -2, marginRight: 4 }} />
                Single Sign-On (SSO)
              </div>
              <div className="setting-desc">Configure Microsoft Entra ID or Google Workspace for your lab</div>
            </div>
            <button className="btn-chip btn-chip-primary" onClick={() => setShowSsoModal(true)}>
              Configure
            </button>
          </div>

          {showSsoModal && user.lab_id && (
            <Suspense fallback={null}>
              <AuthProviderModal
                labId={user.lab_id}
                labName={labName || "My Lab"}
                onClose={() => setShowSsoModal(false)}
              />
            </Suspense>
          )}
        </>
      ) : (
        <div className="setting-row">
          <div className="setting-label">
            <div className="setting-title">
              <Shield size={16} style={{ verticalAlign: -2, marginRight: 4 }} />
              Single Sign-On (SSO)
            </div>
            <div className="setting-desc">Sign in with Microsoft Entra ID or Google Workspace. Included with the Enterprise plan, which a lab admin can upgrade to from Billing.</div>
          </div>
        </div>
      )}

      <div className="setting-row">
        <div className="setting-label">
          <div className="setting-title">Export all lab data</div>
          <div className="setting-desc">Download one zip with every record as spreadsheets (reagents, lots, vials, supplies, orders, audit trail) and every uploaded document, in folders by lot and order</div>
        </div>
        <button className="btn-chip btn-chip-primary" onClick={handleExport} disabled={exporting}>
          <Download size={14} style={{ verticalAlign: -2, marginRight: 4 }} />
          {exporting ? "Preparing…" : "Download"}
        </button>
      </div>

      {canAddSites && siteBilling && (() => {
        const payerName = siteBilling.billed_with_lab_name || labName || "your lab";
        const atLimit = (siteBilling.extra_sites?.length ?? 0) + 1 >= MAX_SITES;
        return (
          <div className="setting-row">
            <div className="setting-label">
              <div className="setting-title">
                <Building2 size={16} style={{ verticalAlign: -2, marginRight: 4 }} />
                Sites
              </div>
              <div className="setting-desc">
                {atLimit ? (
                  <>Your plan covers up to {MAX_SITES} sites. For more, <a href="mailto:support@labaid.io?subject=Enterprise%20quote%20for%20more%20sites">contact us for an Enterprise quote</a>.</>
                ) : (
                  <>Open another location with its own staff, inventory and QC. Sites 2 and 3 are {usd(SITE_YEARLY)} a year each, on {payerName}'s bill.</>
                )}
              </div>
            </div>
            {!atLimit && (
              <button className="btn-chip btn-chip-primary" onClick={() => setShowAddSite(true)}>
                Add a site
              </button>
            )}
            {showAddSite && (
              <Suspense fallback={null}>
                <AddSiteModal
                  payerName={payerName}
                  billingStatus={siteBilling.billing_status}
                  billingInterval={siteBilling.billing_interval ?? "year"}
                  invoiceBilled={siteBilling.collection_method === "send_invoice"}
                  onClose={() => setShowAddSite(false)}
                  onAdded={async (labId, siteName) => {
                    setShowAddSite(false);
                    await switchLab(labId);
                    addToast(`${siteName} added. You're now working in it.`, "success");
                    navigate("/lab-setup");
                  }}
                />
              </Suspense>
            )}
          </div>
        );
      })()}

      {user.role === "lab_admin" && (
        <button
          type="button"
          className="btn-link"
          style={{ marginTop: "var(--space-md)" }}
          onClick={() => navigate("/lab-setup")}
        >
          Run setup wizard
        </button>
      )}
    </div>
  );
}

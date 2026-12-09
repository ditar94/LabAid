/** Public Privacy Policy page, reachable without signing in. */

import { Link } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import PrivacyContent from "../components/PrivacyContent";
import { PRIVACY_EFFECTIVE_DATE } from "../utils/legal";

/** Show the Privacy Policy with a link back to the app, or to the homepage for visitors who are signed out. */
export default function PrivacyPage() {
  const { user } = useAuth();

  return (
    <div className="login-container">
      <div className="login-orb login-orb-1" aria-hidden="true" />
      <div className="login-orb login-orb-2" aria-hidden="true" />
      <div className="login-orb login-orb-3" aria-hidden="true" />

      <div className="login-card login-card--terms">
        {user ? (
          <Link to="/" className="terms-back-link">
            <ArrowLeft size={16} />
            Back
          </Link>
        ) : (
          // The homepage is static HTML outside the app, so a router Link would land on sign-in.
          <a href="/" className="terms-back-link">
            <ArrowLeft size={16} />
            Back to Home
          </a>
        )}

        <h1>Privacy Policy</h1>
        <p className="terms-effective">Effective Date: {PRIVACY_EFFECTIVE_DATE}</p>

        <div className="terms-content">
          <PrivacyContent />
        </div>
      </div>
    </div>
  );
}

/** Public Privacy Policy page, reachable without signing in. */

import { Link } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import PrivacyContent from "../components/PrivacyContent";

/** Show the Privacy Policy with a link back to the app or to sign-in. */
export default function PrivacyPage() {
  const { user } = useAuth();

  return (
    <div className="login-container">
      <div className="login-orb login-orb-1" aria-hidden="true" />
      <div className="login-orb login-orb-2" aria-hidden="true" />
      <div className="login-orb login-orb-3" aria-hidden="true" />

      <div className="login-card login-card--terms">
        <Link to={user ? "/" : "/login"} className="terms-back-link">
          <ArrowLeft size={16} />
          {user ? "Back" : "Back to Login"}
        </Link>

        <h1>Privacy Policy</h1>
        <p className="terms-effective">Effective Date: December 7, 2026</p>

        <div className="terms-content">
          <PrivacyContent />
        </div>
      </div>
    </div>
  );
}

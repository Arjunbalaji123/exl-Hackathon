import React from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { ShieldCheck, LogOut } from 'lucide-react';
import { authService } from '../../services/api';
import { User } from '../../types';
import BackButton from './BackButton';

interface NavbarProps {
  user: User;
  onLogout: () => void;
}


const ROLE_COLORS: Record<string, string> = {
  patient: '#10B981',
  hospital: '#0EA5E9',
  insurer: '#F59E0B',
  admin: '#25c2a1',
};

/**
 * Navbar
 *
 * Sticky application header rendered after authentication.
 * - Displays the MediVerify logo (NavLink to root).
 * - Shows a Back button (hidden on root, see BackButton).
 * - Shows the active user's name + role with NavLink active highlighting.
 * - Provides a Logout button that clears auth and returns to '/'.
 */
export const Navbar: React.FC<NavbarProps> = ({ user, onLogout }) => {
  const navigate = useNavigate();
  const roleColor = ROLE_COLORS[user.user_type] ?? 'var(--accent-primary)';

  const handleLogout = async () => {
    await authService.logout();
    onLogout();
    navigate('/login', { replace: true });
  };

  return (
    <>
      <style>{`
        .nav-logo-link {
          display: flex;
          align-items: center;
          gap: 0.75rem;
          text-decoration: none;
          flex-shrink: 0;
        }
        .nav-logo-link:focus-visible {
          outline: 2px solid var(--accent-primary);
          outline-offset: 3px;
          border-radius: 8px;
        }
        .nav-role-badge {
          display: inline-flex;
          align-items: center;
          padding: 0.2rem 0.55rem;
          border-radius: 999px;
          font-size: 0.65rem;
          font-weight: 700;
          letter-spacing: 0.06em;
          text-transform: uppercase;
          transition: all 0.2s ease;
        }

        .nav-logout-btn {
          display: inline-flex;
          align-items: center;
          gap: 0.4rem;
          padding: 0.5rem 1rem;
          border-radius: 8px;
          font-size: 0.82rem;
          font-weight: 600;
          cursor: pointer;
          background: var(--accent-primary);
          color: #fff;
          border: none;
          font-family: inherit;
          transition: all 0.18s ease;
          box-shadow: 0 2px 10px rgba(37,194,161,0.25);
        }
        .nav-logout-btn:hover {
          opacity: 0.88;
          transform: translateY(-1px);
          box-shadow: 0 4px 16px rgba(37,194,161,0.35);
        }
        .nav-logout-btn:active {
          transform: translateY(0);
        }
      `}</style>

      <header
        id="app-navbar"
        style={{
          position: 'sticky',
          top: 0,
          zIndex: 40,
          background: 'var(--bg-elevated)',
          borderBottom: '1px solid var(--border)',
          boxShadow: 'var(--shadow-sm)',
        }}
      >
        <div
          style={{
            width: '100%',
            padding: '0 2rem',
            minHeight: '72px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '1.5rem',
          }}
        >
          {/* ══ LEFT — Logo + Back Button ══ */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', flexShrink: 0 }}>
            {/* Logo → home route */}
            <NavLink to="/" id="nav-logo" className="nav-logo-link">
              <div
                style={{
                  width: '38px',
                  height: '38px',
                  borderRadius: '50%',
                  background: 'var(--accent-primary)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: '#fff',
                  boxShadow: '0 2px 12px rgba(37,194,161,0.35)',
                  flexShrink: 0,
                }}
              >
                <ShieldCheck style={{ width: '1.25rem', height: '1.25rem' }} />
              </div>
              <span
                style={{
                  fontSize: '1.35rem',
                  fontWeight: 800,
                  color: 'var(--text-primary)',
                  letterSpacing: '-0.02em',
                }}
              >
                MediVerify
              </span>
            </NavLink>

            {/* Global back button (hidden on '/') */}
            <BackButton />
          </div>



          {/* ══ RIGHT — User info + Logout ══ */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.9rem', flexShrink: 0 }}>
            {/* User badge */}
            <div
              className="hidden lg:flex"
              style={{ flexDirection: 'column', alignItems: 'flex-end', gap: '2px' }}
            >
              <span
                style={{
                  fontSize: '0.88rem',
                  fontWeight: 700,
                  color: 'var(--text-primary)',
                  lineHeight: 1.2,
                }}
              >
                {user.full_name}
              </span>
              <span
                className="nav-role-badge"
                style={{
                  background: `${roleColor}18`,
                  border: `1px solid ${roleColor}40`,
                  color: roleColor,
                }}
              >
                {user.user_type} Portal
              </span>
            </div>

            {/* Logout */}
            <button
              id="nav-logout-btn"
              onClick={handleLogout}
              className="nav-logout-btn"
              aria-label="Log out"
            >
              <LogOut style={{ width: '15px', height: '15px' }} />
              <span className="hidden sm:inline">Logout</span>
            </button>
          </div>
        </div>
      </header>
    </>
  );
};

export default Navbar;

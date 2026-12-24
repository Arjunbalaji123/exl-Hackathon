import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ShieldCheck,
  Mail,
  Lock,
  UserPlus,
  LogIn,
  User,
  Hospital,
  Shield,
  Settings,
  Eye,
  EyeOff,
} from 'lucide-react';
import { authService } from '../services/api';
import { toast } from 'react-toastify';

/* ─── Role definitions ─── */
const ROLES = [
  {
    id: 'patient',
    label: 'Patient',
    icon: User,
    accent: '#10B981',
    fill: 'rgba(16,185,129,0.15)',
    border: 'rgba(16,185,129,0.4)',
    description: 'View & track your medical bills',
  },
  {
    id: 'hospital',
    label: 'Hospital',
    icon: Hospital,
    accent: '#10B981',
    fill: 'rgba(16,185,129,0.15)',
    border: 'rgba(16,185,129,0.4)',
    description: 'Submit & verify patient bills',
  },
  {
    id: 'insurer',
    label: 'Insurer',
    icon: Shield,
    accent: '#10B981',
    fill: 'rgba(16,185,129,0.15)',
    border: 'rgba(16,185,129,0.4)',
    description: 'Adjudicate claims with confidence',
  },
  {
    id: 'admin',
    label: 'Admin',
    icon: Settings,
    accent: '#10B981',
    fill: 'rgba(16,185,129,0.15)',
    border: 'rgba(16,185,129,0.4)',
    description: 'Monitor the entire network',
  },
] as const;

type RoleId = typeof ROLES[number]['id'];

interface LoginProps {
  onLoginSuccess: () => void;
}

export const Login: React.FC<LoginProps> = ({ onLoginSuccess }) => {
  const navigate = useNavigate();
  const [isRegister, setIsRegister] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [userType, setUserType] = useState<RoleId>('patient');
  const [isLoading, setIsLoading] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const activeIndex = ROLES.findIndex((r) => r.id === userType);
  const activeRole = ROLES[activeIndex];

  const handleRoleChange = (id: RoleId) => {
    // Switching login portals clears stale form inputs and errors to prevent cross-role reuse
    setUserType(id);
    setEmail('');
    setPassword('');
    setAuthError(null);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    if (!email.trim() || !password) {
      const msg = 'Please enter your email and password.';
      setAuthError(msg);
      toast.warning(msg);
      return;
    }
    setIsLoading(true);
    try {
      if (isRegister) {
        if (!fullName.trim()) {
          const msg = 'Please enter your full name.';
          setAuthError(msg);
          toast.warning(msg);
          setIsLoading(false);
          return;
        }
        await authService.register(email.trim(), password, userType, fullName.trim());
        toast.success('Registration successful!');
      } else {
        await authService.login(email.trim(), password, userType);
        toast.success('Login successful!');
      }
      onLoginSuccess();
    } catch (err: any) {
      const msg =
        err?.response?.data?.detail ||
        err?.message ||
        'Invalid credentials or access not permitted for this login portal.';
      setAuthError(msg);
      toast.error(msg);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div
      style={{
        height: '100vh',
        width: '100vw',
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '0 1rem',
        background: '#F8FAFC',
        position: 'relative',
        color: '#1E293B',
        fontFamily: 'Inter, system-ui, -apple-system, sans-serif',
      }}
    >
      {/* Top-Right Waves */}
      <div
        style={{
          position: 'absolute',
          top: 0,
          right: 0,
          width: '50vw',
          height: '50vh',
          pointerEvents: 'none',
          zIndex: 0,
        }}
      >
        <svg
          viewBox="0 0 500 500"
          width="100%"
          height="100%"
          preserveAspectRatio="none"
          xmlns="http://www.w3.org/2000/svg"
        >
          <defs>
            <linearGradient id="gradient-tr-1" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#A7F3D0" stopOpacity="0.45" />
              <stop offset="100%" stopColor="#10B981" stopOpacity="0.05" />
            </linearGradient>
            <linearGradient id="gradient-tr-2" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#6EE7B7" stopOpacity="0.35" />
              <stop offset="100%" stopColor="#059669" stopOpacity="0.02" />
            </linearGradient>
            <linearGradient id="gradient-tr-3" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#34D399" stopOpacity="0.3" />
              <stop offset="100%" stopColor="#10B981" stopOpacity="0.01" />
            </linearGradient>
          </defs>
          <path d="M 150,0 C 150,150 350,250 500,350 L 500,0 Z" fill="url(#gradient-tr-1)" />
          <path d="M 250,0 C 250,100 400,180 500,250 L 500,0 Z" fill="url(#gradient-tr-2)" />
          <path d="M 350,0 C 350,50 450,100 500,150 L 500,0 Z" fill="url(#gradient-tr-3)" />
        </svg>
      </div>

      {/* Bottom-Left Waves */}
      <div
        style={{
          position: 'absolute',
          bottom: 0,
          left: 0,
          width: '50vw',
          height: '50vh',
          pointerEvents: 'none',
          zIndex: 0,
        }}
      >
        <svg
          viewBox="0 0 500 500"
          width="100%"
          height="100%"
          preserveAspectRatio="none"
          xmlns="http://www.w3.org/2000/svg"
        >
          <defs>
            <linearGradient id="gradient-bl-1" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#A7F3D0" stopOpacity="0.45" />
              <stop offset="100%" stopColor="#10B981" stopOpacity="0.05" />
            </linearGradient>
            <linearGradient id="gradient-bl-2" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#6EE7B7" stopOpacity="0.35" />
              <stop offset="100%" stopColor="#059669" stopOpacity="0.02" />
            </linearGradient>
            <linearGradient id="gradient-bl-3" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#34D399" stopOpacity="0.3" />
              <stop offset="100%" stopColor="#10B981" stopOpacity="0.01" />
            </linearGradient>
          </defs>
          <path d="M 0,150 C 150,150 250,350 350,500 L 0,500 Z" fill="url(#gradient-bl-1)" />
          <path d="M 0,280 C 100,280 180,400 250,500 L 0,500 Z" fill="url(#gradient-bl-2)" />
          <path d="M 0,380 C 50,380 100,450 150,500 L 0,500 Z" fill="url(#gradient-bl-3)" />
        </svg>
      </div>

      {/* Centered Login Container */}
      <div
        style={{
          position: 'relative',
          zIndex: 1,
          width: '100%',
          maxWidth: '540px',
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        {/* Card */}
        <div
          style={{
            background: '#FFFFFF',
            borderRadius: '24px',
            border: '1px solid #E2E8F0',
            boxShadow: '0 20px 48px rgba(16, 185, 129, 0.05), 0 1px 3px rgba(0,0,0,0.01)',
            padding: '3rem',
            width: '100%',
            display: 'flex',
            flexDirection: 'column',
            gap: '1.5rem',
          }}
        >
          {/* Back Link inside the Card */}
          <button
            onClick={() => navigate('/')}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.35rem',
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              color: '#64748B',
              fontSize: '0.85rem',
              fontWeight: 600,
              padding: '0',
              letterSpacing: '0.01em',
              transition: 'color 0.15s ease',
              alignSelf: 'flex-start',
            }}
            onMouseEnter={(e) => ((e.currentTarget as HTMLButtonElement).style.color = '#10B981')}
            onMouseLeave={(e) => ((e.currentTarget as HTMLButtonElement).style.color = '#64748B')}
          >
            ← Back to Home
          </button>

          <div style={{ display: 'flex', alignItems: 'center', gap: '1rem' }}>
            <div
              style={{
                width: '56px',
                height: '56px',
                borderRadius: '14px',
                background: 'rgba(16, 185, 129, 0.1)',
                border: '1px solid rgba(16, 185, 129, 0.2)',
                color: '#10B981',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                flexShrink: 0,
              }}
            >
              <ShieldCheck style={{ width: '30px', height: '30px' }} />
            </div>
            <div>
              <h1
                style={{
                  fontSize: '1.8rem',
                  fontWeight: 800,
                  color: '#1E293B',
                  letterSpacing: '-0.02em',
                  lineHeight: 1.1,
                  margin: 0,
                }}
              >
                MediVerify
              </h1>
              <p style={{ fontSize: '0.9rem', color: '#64748B', marginTop: '4px', margin: 0 }}>
                Cryptographic Blockchain · Medical Ledger
              </p>
            </div>
          </div>

          {/* LOGIN AS */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
            <span
              style={{
                fontSize: '0.8rem',
                fontWeight: 700,
                textTransform: 'uppercase',
                letterSpacing: '0.10em',
                color: '#94A3B8',
              }}
            >
              {isRegister ? 'Sign Up As' : 'Login As'}
            </span>

            {/* Tabs container */}
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.25rem' }}>
              {ROLES.filter((role) => !isRegister || role.id === 'patient' || role.id === 'hospital').map((role) => {
                const Icon = role.icon;
                const isActive = role.id === userType;
                return (
                  <button
                    key={role.id}
                    type="button"
                    onClick={() => handleRoleChange(role.id)}
                    style={{
                      flex: 1,
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '4px',
                      padding: '0.75rem 0.5rem',
                      borderRadius: '16px',
                      border: 'none',
                      background: isActive ? 'rgba(16, 185, 129, 0.15)' : 'transparent',
                      cursor: 'pointer',
                      color: isActive ? '#065F46' : '#94A3B8',
                      fontWeight: isActive ? 700 : 500,
                      transition: 'all 0.2s ease',
                    }}
                  >
                    <Icon style={{ width: '20px', height: '20px', flexShrink: 0, color: isActive ? '#059669' : '#94A3B8' }} />
                    <span style={{ fontSize: '0.85rem', letterSpacing: '0.02em' }}>
                      {role.label}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Description Info Box */}
            <div
              style={{
                marginTop: '0.5rem',
                display: 'flex',
                alignItems: 'center',
                gap: '0.6rem',
                padding: '0.85rem 1.1rem',
                borderRadius: '8px',
                background: '#FFFFFF',
                border: '1px solid #E2E8F0',
                boxShadow: '0 1px 2px rgba(0,0,0,0.02)',
              }}
            >
              {React.createElement(activeRole.icon, {
                style: { width: '18px', height: '18px', color: '#64748B', flexShrink: 0 },
              })}
              <span style={{ fontSize: '0.95rem', color: '#334155', fontWeight: 500 }}>
                {activeRole.description}
              </span>
            </div>
          </div>

          {/* AUTHENTICATE */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
            <span
              style={{
                fontSize: '0.8rem',
                fontWeight: 700,
                textTransform: 'uppercase',
                letterSpacing: '0.10em',
                color: '#94A3B8',
              }}
            >
              {isRegister ? 'Create Account' : 'Authenticate'}
            </span>

            <form
              id="login-auth-form"
              onSubmit={handleSubmit}
              style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}
            >
              {/* Full Name — register only */}
              {isRegister && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                  <label
                    style={{
                      fontSize: '0.8rem',
                      fontWeight: 700,
                      textTransform: 'uppercase',
                      letterSpacing: '0.07em',
                      color: '#475569',
                    }}
                  >
                    Full Name
                  </label>
                  <div style={{ position: 'relative', width: '100%' }}>
                    <input
                      type="text"
                      placeholder="e.g. John Doe"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      style={{
                        width: '100%',
                        padding: '1.1rem 1.25rem 1.1rem 3.5rem',
                        fontSize: '1.05rem',
                        border: '1px solid #CBD5E1',
                        borderRadius: '14px',
                        background: '#FFFFFF',
                        color: '#1E293B',
                        outline: 'none',
                        transition: 'border-color 0.2s, box-shadow 0.2s',
                      }}
                      onFocus={(e) => {
                        e.target.style.borderColor = '#10B981';
                        e.target.style.boxShadow = '0 0 0 3px rgba(16, 185, 129, 0.12)';
                      }}
                      onBlur={(e) => {
                        e.target.style.borderColor = '#CBD5E1';
                        e.target.style.boxShadow = 'none';
                      }}
                    />
                    <User
                      style={{
                        position: 'absolute',
                        left: '1.25rem',
                        top: '50%',
                        transform: 'translateY(-50%)',
                        width: '22px',
                        height: '22px',
                        color: '#94A3B8',
                        pointerEvents: 'none',
                      }}
                    />
                  </div>
                </div>
              )}

              {/* Email Address */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                <label
                  style={{
                    fontSize: '0.8rem',
                    fontWeight: 700,
                    textTransform: 'uppercase',
                    letterSpacing: '0.07em',
                    color: '#475569',
                  }}
                >
                  Email Address
                </label>
                <div style={{ position: 'relative', width: '100%' }}>
                  <input
                    type="email"
                    placeholder={`${userType}@example.com`}
                    autoComplete="off"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    style={{
                      width: '100%',
                      padding: '1.1rem 1.25rem 1.1rem 3.5rem',
                      fontSize: '1.05rem',
                      border: '1px solid #CBD5E1',
                      borderRadius: '14px',
                      background: '#FFFFFF',
                      color: '#1E293B',
                      outline: 'none',
                      transition: 'border-color 0.2s, box-shadow 0.2s',
                    }}
                    onFocus={(e) => {
                      e.target.style.borderColor = '#10B981';
                      e.target.style.boxShadow = '0 0 0 3px rgba(16, 185, 129, 0.12)';
                    }}
                    onBlur={(e) => {
                      e.target.style.borderColor = '#CBD5E1';
                      e.target.style.boxShadow = 'none';
                    }}
                  />
                  <Mail
                    style={{
                      position: 'absolute',
                      left: '1.25rem',
                      top: '50%',
                      transform: 'translateY(-50%)',
                      width: '22px',
                      height: '22px',
                      color: '#94A3B8',
                      pointerEvents: 'none',
                    }}
                  />
                </div>
              </div>

              {/* Password */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                <label
                  style={{
                    fontSize: '0.8rem',
                    fontWeight: 700,
                    textTransform: 'uppercase',
                    letterSpacing: '0.07em',
                    color: '#475569',
                  }}
                >
                  Password
                </label>
                <div style={{ position: 'relative', width: '100%' }}>
                  <input
                    type={showPassword ? 'text' : 'password'}
                    placeholder="••••••••"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    style={{
                      width: '100%',
                      padding: '1.1rem 3.5rem 1.1rem 3.5rem',
                      fontSize: '1.05rem',
                      border: '1px solid #CBD5E1',
                      borderRadius: '14px',
                      background: '#FFFFFF',
                      color: '#1E293B',
                      outline: 'none',
                      transition: 'border-color 0.2s, box-shadow 0.2s',
                    }}
                    onFocus={(e) => {
                      e.target.style.borderColor = '#10B981';
                      e.target.style.boxShadow = '0 0 0 3px rgba(16, 185, 129, 0.12)';
                    }}
                    onBlur={(e) => {
                      e.target.style.borderColor = '#CBD5E1';
                      e.target.style.boxShadow = 'none';
                    }}
                  />
                  <Lock
                    style={{
                      position: 'absolute',
                      left: '1.25rem',
                      top: '50%',
                      transform: 'translateY(-50%)',
                      width: '22px',
                      height: '22px',
                      color: '#94A3B8',
                      pointerEvents: 'none',
                    }}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    title={showPassword ? 'Hide password' : 'Show password'}
                    style={{
                      position: 'absolute',
                      right: '1.25rem',
                      top: '50%',
                      transform: 'translateY(-50%)',
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      padding: '0',
                      display: 'flex',
                      alignItems: 'center',
                      color: '#94A3B8',
                    }}
                  >
                    {showPassword ? <EyeOff style={{ width: '20px', height: '20px' }} /> : <Eye style={{ width: '20px', height: '20px' }} />}
                  </button>
                </div>
              </div>
            </form>
          </div>

          {/* Submit button & toggle row */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem', marginTop: '0.5rem' }}>
            {authError && (
              <div
                role="alert"
                style={{
                  padding: '0.75rem 1rem',
                  borderRadius: '10px',
                  background: '#FEF2F2',
                  border: '1px solid #FECACA',
                  color: '#B91C1C',
                  fontSize: '0.88rem',
                  fontWeight: 600,
                }}
              >
                {authError}
              </div>
            )}
            <button
              type="submit"
              form="login-auth-form"
              disabled={isLoading}
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: '0.5rem',
                padding: '0.95rem 1.5rem',
                borderRadius: '12px',
                background: '#10B981',
                color: '#FFFFFF',
                fontSize: '1.05rem',
                fontWeight: 700,
                border: 'none',
                cursor: isLoading ? 'not-allowed' : 'pointer',
                opacity: isLoading ? 0.75 : 1,
                boxShadow: '0 4px 14px rgba(16, 185, 129, 0.25)',
                transition: 'all 0.2s ease',
              }}
              onMouseEnter={(e) => {
                if (!isLoading) {
                  e.currentTarget.style.background = '#059669';
                  e.currentTarget.style.transform = 'translateY(-1px)';
                  e.currentTarget.style.boxShadow = '0 6px 20px rgba(16, 185, 129, 0.35)';
                }
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.background = '#10B981';
                e.currentTarget.style.transform = 'translateY(0)';
                e.currentTarget.style.boxShadow = '0 4px 14px rgba(16, 185, 129, 0.25)';
              }}
            >
              {isRegister ? <UserPlus style={{ width: '22px', height: '22px' }} /> : <LogIn style={{ width: '22px', height: '22px' }} />}
              {isLoading
                ? 'Processing…'
                : isRegister
                  ? `Register as ${activeRole.label}`
                  : `Sign In as ${activeRole.label}`}
            </button>

            <div style={{ textAlign: 'center' }}>
              <button
                type="button"
                onClick={() => { setIsRegister(!isRegister); setUserType('patient'); }}
                style={{
                  fontSize: '0.95rem',
                  fontWeight: 600,
                  color: '#10B981',
                  cursor: 'pointer',
                  background: 'none',
                  border: 'none',
                  outline: 'none',
                  transition: 'color 0.2s',
                }}
                onMouseEnter={(e) => (e.currentTarget.style.color = '#059669')}
                onMouseLeave={(e) => (e.currentTarget.style.color = '#10B981')}
              >
                {isRegister
                  ? 'Already have an account? Sign In'
                  : "Don't have an account? Register"}
              </button>
            </div>
          </div>
        </div>

        {/* Footer */}
        <div
          style={{
            marginTop: '2rem',
            textAlign: 'center',
            fontSize: '0.85rem',
            color: '#94A3B8',
            fontWeight: 500,
            lineHeight: 1.4,
          }}
        >
          Powered by MediVerify Distributed Ledger. Session secured with Cryptographic Blockchain.
        </div>
      </div>
    </div>
  );
};

export default Login;

import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ShieldCheck,
  Lock,
  Zap,
  Database,
  FileSearch,
  Users,
  ArrowRight,
  CheckCircle2,
  Globe,
  Activity,
  Hash,
  Eye,
  AlertTriangle,
  Cpu,
} from 'lucide-react';
import { useTheme } from '../context/ThemeContext';

// LandingPage no longer needs a prop — navigation is handled via useNavigate
interface LandingPageProps { }

/* ─── Animated Counter ─── */
const AnimatedCounter: React.FC<{ end: number; suffix?: string; duration?: number }> = ({
  end,
  suffix = '',
  duration = 2000,
}) => {
  const [count, setCount] = useState(0);
  const ref = useRef<HTMLSpanElement>(null);
  const started = useRef(false);

  useEffect(() => {
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting && !started.current) {
          started.current = true;
          const startTime = performance.now();
          const tick = (now: number) => {
            const progress = Math.min((now - startTime) / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3);
            setCount(Math.round(eased * end));
            if (progress < 1) requestAnimationFrame(tick);
          };
          requestAnimationFrame(tick);
        }
      },
      { threshold: 0.5 }
    );
    if (ref.current) observer.observe(ref.current);
    return () => observer.disconnect();
  }, [end, duration]);

  return (
    <span ref={ref}>
      {count.toLocaleString()}
      {suffix}
    </span>
  );
};


/* ─── Feature Card ─── */
const FeatureCard: React.FC<{
  icon: React.ReactNode;
  title: string;
  description: string;
  accent: string;
  delay?: number;
}> = ({ icon, title, description, accent, delay = 0 }) => (
  <div
    className="card"
    style={{
      display: 'flex',
      flexDirection: 'column',
      gap: '1rem',
      animation: `fadeSlideUp 0.6s ease both`,
      animationDelay: `${delay}ms`,
      cursor: 'default',
      borderTop: `2px solid ${accent}`,
    }}
  >
    <div
      style={{
        width: '48px',
        height: '48px',
        borderRadius: '14px',
        background: `${accent}18`,
        border: `1px solid ${accent}40`,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        color: accent,
        boxShadow: `0 0 20px ${accent}20`,
        flexShrink: 0,
      }}
    >
      {icon}
    </div>
    <div>
      <h3
        style={{
          fontSize: '1rem',
          fontWeight: 700,
          color: 'var(--text-primary)',
          marginBottom: '0.5rem',
          letterSpacing: '-0.01em',
        }}
      >
        {title}
      </h3>
      <p style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', lineHeight: 1.65 }}>
        {description}
      </p>
    </div>
  </div>
);

/* ─── Role Card ─── */
const RoleCard: React.FC<{
  icon: React.ReactNode;
  role: string;
  description: string;
  perks: string[];
  accent: string;
  onLogin: () => void;
}> = ({ icon, role, description, perks, accent, onLogin }) => (
  <div
    className="card"
    style={{
      display: 'flex',
      flexDirection: 'column',
      gap: '1.25rem',
      borderLeft: `3px solid ${accent}`,
      transition: 'all 0.2s ease',
    }}
    onMouseEnter={(e) => {
      (e.currentTarget as HTMLDivElement).style.transform = 'translateY(-4px)';
      (e.currentTarget as HTMLDivElement).style.boxShadow = `0 16px 48px ${accent}22`;
    }}
    onMouseLeave={(e) => {
      (e.currentTarget as HTMLDivElement).style.transform = 'translateY(0)';
      (e.currentTarget as HTMLDivElement).style.boxShadow = '';
    }}
  >
    <div style={{ display: 'flex', alignItems: 'center', gap: '0.85rem' }}>
      <div
        style={{
          width: '44px',
          height: '44px',
          borderRadius: '12px',
          background: `${accent}18`,
          border: `1px solid ${accent}40`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: accent,
          flexShrink: 0,
        }}
      >
        {icon}
      </div>
      <div>
        <div style={{ fontSize: '1rem', fontWeight: 700, color: 'var(--text-primary)' }}>
          {role}
        </div>
        <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>{description}</div>
      </div>
    </div>
    <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.55rem' }}>
      {perks.map((perk) => (
        <li
          key={perk}
          style={{ display: 'flex', alignItems: 'center', gap: '0.55rem', fontSize: '0.82rem', color: 'var(--text-secondary)' }}
        >
          <CheckCircle2 style={{ width: '14px', height: '14px', color: accent, flexShrink: 0 }} />
          {perk}
        </li>
      ))}
    </ul>
    <button
      onClick={onLogin}
      style={{
        marginTop: 'auto',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: '0.45rem',
        padding: '0.65rem 1.25rem',
        borderRadius: '10px',
        border: `1px solid ${accent}40`,
        background: `${accent}14`,
        color: accent,
        fontSize: '0.82rem',
        fontWeight: 700,
        cursor: 'pointer',
        transition: 'all 0.18s ease',
        letterSpacing: '0.02em',
      }}
      onMouseEnter={(e) => {
        (e.currentTarget as HTMLButtonElement).style.background = accent;
        (e.currentTarget as HTMLButtonElement).style.color = '#fff';
      }}
      onMouseLeave={(e) => {
        (e.currentTarget as HTMLButtonElement).style.background = `${accent}14`;
        (e.currentTarget as HTMLButtonElement).style.color = accent;
      }}
    >
      Access Portal <ArrowRight style={{ width: '14px', height: '14px' }} />
    </button>
  </div>
);

/* ─── How It Works Step ─── */
const StepCard: React.FC<{ step: number; title: string; description: string; icon: React.ReactNode }> = ({
  step,
  title,
  description,
  icon,
}) => (
  <div style={{ display: 'flex', gap: '1.25rem', alignItems: 'flex-start' }}>
    <div style={{ position: 'relative', flexShrink: 0 }}>
      <div
        style={{
          width: '52px',
          height: '52px',
          borderRadius: '14px',
          background: 'linear-gradient(135deg,rgba(37,194,161,0.2),rgba(37,194,161,0.1))',
          border: '1px solid rgba(37,194,161,0.35)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: 'var(--accent-primary)',
          boxShadow: '0 0 24px rgba(37,194,161,0.18)',
        }}
      >
        {icon}
      </div>
      <div
        style={{
          position: 'absolute',
          top: '-8px',
          right: '-8px',
          width: '22px',
          height: '22px',
          borderRadius: '50%',
          background: 'var(--accent-primary)',
          color: '#fff',
          fontSize: '0.68rem',
          fontWeight: 800,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          boxShadow: '0 2px 8px rgba(37,194,161,0.4)',
        }}
      >
        {step}
      </div>
    </div>
    <div>
      <h4 style={{ fontSize: '0.95rem', fontWeight: 700, color: 'var(--text-primary)', marginBottom: '0.35rem' }}>
        {title}
      </h4>
      <p style={{ fontSize: '0.83rem', color: 'var(--text-secondary)', lineHeight: 1.6 }}>
        {description}
      </p>
    </div>
  </div>
);


/* ─── Main Landing Page ─── */
export const LandingPage: React.FC<LandingPageProps> = () => {
  const { theme } = useTheme();
  const navigate = useNavigate();
  const [scrolled, setScrolled] = useState(false);

  /** Navigate to the login page using the History API (no page reload). */
  const goToLogin = () => navigate('/login');

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 40);
    window.addEventListener('scroll', onScroll);
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  const features = [
    {
      icon: <Lock style={{ width: '22px', height: '22px' }} />,
      title: 'SHA-256 Cryptographic Hashing',
      description:
        'Every medical bill is hashed with SHA-256 and linked immutably into the chain. Tampering with any record is instantly detectable.',
      accent: '#25c2a1',
    },
    {
      icon: <Database style={{ width: '22px', height: '22px' }} />,
      title: 'Append-Only Ledger',
      description:
        'Built on PostgreSQL with hash-linked blocks. Records can only be added — never modified or deleted — ensuring a permanent audit trail.',
      accent: '#0EA5E9',
    },
    {
      icon: <Zap style={{ width: '22px', height: '22px' }} />,
      title: 'O(1) Sub-Millisecond Verification',
      description:
        'Bill authenticity checks complete in under 1ms using an in-memory hash cache (LRU, 4096 entries). No full-chain scan needed.',
      accent: '#F59E0B',
    },
    {
      icon: <Eye style={{ width: '22px', height: '22px' }} />,
      title: 'Real-Time Fraud Detection',
      description:
        'Automated chain integrity scans surface tampered blocks instantly. WebSocket push delivers live alerts to dashboards across all roles.',
      accent: '#EF4444',
    },
    {
      icon: <FileSearch style={{ width: '22px', height: '22px' }} />,
      title: 'Full Audit Trail',
      description:
        'Every action — submissions, verifications, claim decisions — is logged with timestamps, user identity, and IP for full accountability.',
      accent: '#10B981',
    },
    {
      icon: <Globe style={{ width: '22px', height: '22px' }} />,
      title: 'Multi-Role Stakeholder Portals',
      description:
        'Four purpose-built dashboards for patients, hospitals, insurers, and admins, each with role-scoped data and functionality.',
      accent: '#25c2a1',
    },
  ];

  const roles = [
    {
      icon: <Users style={{ width: '20px', height: '20px' }} />,
      role: 'Patient',
      description: 'View & manage your medical bills',
      accent: '#10B981',
      perks: ['Track all submitted claims', 'View verification status', 'Download bill receipts', 'Upload supporting documents'],
    },
    {
      icon: <Activity style={{ width: '20px', height: '20px' }} />,
      role: 'Hospital Provider',
      description: 'Submit & verify patient bills',
      accent: '#0EA5E9',
      perks: ['Submit bills to ledger', 'Batch verification tools', 'Integrity audit reports', 'Claims management'],
    },
    {
      icon: <ShieldCheck style={{ width: '20px', height: '20px' }} />,
      role: 'Insurer',
      description: 'Adjudicate claims with confidence',
      accent: '#F59E0B',
      perks: ['Review verified claims', 'Approve or reject bills', 'Fraud risk scoring', 'Policy compliance checks'],
    },
    {
      icon: <Cpu style={{ width: '20px', height: '20px' }} />,
      role: 'System Admin',
      description: 'Monitor the entire network',
      accent: '#25c2a1',
      perks: ['Full chain oversight', 'User management', 'System-wide audit logs', 'Tamper detection alerts'],
    },
  ];

  const steps = [
    {
      step: 1,
      icon: <FileSearch style={{ width: '22px', height: '22px' }} />,
      title: 'Bill Submitted',
      description: 'A hospital submits a medical bill. The system hashes the bill data with SHA-256 and assigns a unique bill hash.',
    },
    {
      step: 2,
      icon: <Hash style={{ width: '22px', height: '22px' }} />,
      title: 'Block Appended to Chain',
      description: 'The bill hash is linked to the previous block\'s hash and written as a new immutable block in the PostgreSQL ledger.',
    },
    {
      step: 3,
      icon: <Eye style={{ width: '22px', height: '22px' }} />,
      title: 'Insurer Verifies',
      description: 'The insurer queries the ledger. The O(1) hash-cache returns a cryptographic proof in under 1ms — no full-chain scan.',
    },
    {
      step: 4,
      icon: <CheckCircle2 style={{ width: '22px', height: '22px' }} />,
      title: 'Claim Approved or Flagged',
      description: 'If verified, the claim is approved and the audit log updated. Tampered or missing records are flagged with alerts.',
    },
  ];

  const stats = [
    { value: 99, suffix: '.9%', label: 'Uptime SLA', accent: '#10B981' },
    { value: 1, suffix: 'ms', label: 'Avg. Verification', accent: '#0EA5E9' },
    { value: 4096, suffix: '', label: 'LRU Cache Slots', accent: '#25c2a1' },
    { value: 100, suffix: '%', label: 'Tamper-Evident', accent: '#F59E0B' },
  ];

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg-primary)', color: 'var(--text-primary)' }}>

      {/* ── Keyframes (inline style tag) ── */}
      <style>{`
        @keyframes floatParticle {
          0%, 100% { transform: translateY(0) scale(1); opacity: 0.6; }
          50%       { transform: translateY(-24px) scale(1.4); opacity: 1; }
        }
        @keyframes fadeSlideUp {
          from { opacity: 0; transform: translateY(20px); }
          to   { opacity: 1; transform: translateY(0); }
        }
        @keyframes pulseBorder {
          0%, 100% { box-shadow: 0 0 0 0 rgba(37,194,161,0.35); }
          50%       { box-shadow: 0 0 0 8px rgba(37,194,161,0); }
        }
        @keyframes heroGlow {
          0%, 100% { opacity: 0.06; }
          50%       { opacity: 0.12; }
        }
        @keyframes spin-slow { to { transform: rotate(360deg); } }
        .landing-nav-scrolled {
          backdrop-filter: blur(24px) !important;
          box-shadow: 0 1px 32px rgba(0,0,0,0.22) !important;
        }
        .hero-cta-btn:hover { transform: translateY(-2px) scale(1.02); }
        .hero-cta-btn:active { transform: translateY(0) scale(1); }
        .scroll-indicator { animation: fadeSlideUp 1.2s ease 1.5s both; }
      `}</style>

      {/* ════════════════════════════════════════
          NAVBAR
      ════════════════════════════════════════ */}
      {/* ════════════════════════════════════════
          NAVBAR (BINKE STYLE)
      ════════════════════════════════════════ */}
      <div style={{ position: 'fixed', top: 0, left: 0, right: 0, zIndex: 50, transition: 'all 0.3s ease' }} className={scrolled ? 'landing-nav-scrolled' : ''}>

        {/* Main Navbar */}
        <nav
          style={{
            background: 'var(--bg-elevated)',
            boxShadow: scrolled ? 'var(--shadow-sm)' : 'none',
            borderBottom: scrolled ? 'none' : '1px solid var(--border)',
          }}
        >
          <div
            style={{
              width: '100%',
              padding: '0 2rem',
              height: '80px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            {/* Logo */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexShrink: 0 }}>
              <div
                style={{
                  width: '40px',
                  height: '40px',
                  borderRadius: '50%',
                  background: 'var(--accent-primary)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: '#fff',
                }}
              >
                <ShieldCheck style={{ width: '22px', height: '22px' }} />
              </div>
              <div style={{ fontSize: '1.5rem', fontWeight: 800, color: 'var(--text-primary)', letterSpacing: '-0.02em' }}>
                MediVerify
              </div>
            </div>

            {/* Nav links */}
            <div className="hidden md:flex" style={{ gap: '2rem', alignItems: 'center' }}>
              {['HOME', 'ABOUT', 'FEATURES', 'PORTALS', 'CONTACT'].map((link) => (
                <a
                  key={link}
                  href={`#${link.toLowerCase()}`}
                  style={{
                    fontSize: '0.8rem',
                    fontWeight: 700,
                    color: 'var(--text-primary)',
                    textDecoration: 'none',
                    transition: 'color 0.2s ease',
                  }}
                  onMouseEnter={(e) => ((e.currentTarget as HTMLAnchorElement).style.color = 'var(--accent-primary)')}
                  onMouseLeave={(e) => ((e.currentTarget as HTMLAnchorElement).style.color = 'var(--text-primary)')}
                >
                  {link}
                </a>
              ))}
              <a href="/benchmark" style={{ fontSize: '0.8rem', fontWeight: 700, color: 'var(--text-primary)', textDecoration: 'none' }}>
                DRG BENCHMARK
              </a>
            </div>

            {/* Right actions */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', flexShrink: 0 }}>

              <button
                id="landing-login-btn"
                onClick={goToLogin}
                className="btn btn-primary"
                style={{ padding: '0.8rem 1.5rem', fontSize: '0.85rem', borderRadius: '4px', background: 'var(--accent-primary)', color: '#fff', display: 'flex', alignItems: 'center', gap: '0.5rem', border: 'none', cursor: 'pointer' }}
              >
                <Lock style={{ width: '16px', height: '16px' }} />
                Portal Login
              </button>
            </div>
          </div>
        </nav>
      </div>

      {/* ════════════════════════════════════════
          HERO SECTION (BINKE STYLE)
      ════════════════════════════════════════ */}
      <section
        id="hero"
        style={{
          position: 'relative',
          paddingTop: '180px',
          paddingBottom: '5rem',
          background: `linear-gradient(rgba(255, 255, 255, 0.85), rgba(255, 255, 255, 0.95)), url('https://images.unsplash.com/photo-1551076805-e18690c5e53b?auto=format&fit=crop&w=1920&q=80') center/cover`,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          borderBottom: '1px solid var(--border)',
        }}
      >
        <div
          style={{
            maxWidth: '1440px',
            margin: '0 auto',
            padding: '0 2rem',
            width: '100%',
            textAlign: 'left',
            display: 'flex',
            flexDirection: 'column',
            gap: '1rem',
          }}
        >
          <div
            style={{
              display: 'inline-block',
              background: 'var(--accent-primary)',
              color: '#fff',
              padding: '0.4rem 1rem',
              fontWeight: 800,
              fontSize: '1.2rem',
              letterSpacing: '0.05em',
              width: 'max-content',
            }}
          >
            TRUST IN HEALTHCARE
          </div>
          <h1
            style={{
              fontSize: 'clamp(2.5rem, 5vw, 4rem)',
              fontWeight: 800,
              color: 'var(--text-primary)',
              lineHeight: 1.1,
              margin: '0 0 1rem 0',
              textShadow: '0 2px 10px rgba(255,255,255,0.8)',
            }}
          >
            Medical Claims Verification, Reimagined with Blockchain
          </h1>
          <p
            style={{
              fontSize: '1.1rem',
              color: 'var(--text-secondary)',
              maxWidth: '1000px',
              lineHeight: 1.6,
              marginBottom: '2rem',
              textShadow: '0 1px 5px rgba(255,255,255,0.8)',
            }}
          >
            MediVerify leverages cryptographic ledgers and real-time AI to eliminate fraud, accelerate approvals, and bring complete transparency to insurers, hospitals, and patients.
          </p>
        </div>

        {/* Portal Cards — in normal document flow, no overlap */}
        <div
          style={{
            width: '100%',
            maxWidth: '1440px',
            margin: '3rem auto 0',
            padding: '0 2rem',
          }}
        >
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
              gap: '0',
              boxShadow: 'var(--shadow-lg)',
            }}
          >
            {/* Card 1 */}
            <div style={{ background: '#fff', padding: '2.5rem', border: '1px solid var(--border)', display: 'flex', flexDirection: 'column', gap: '1rem', borderTop: '4px solid var(--accent-primary)' }}>
              <div style={{ fontSize: '2rem', fontWeight: 300, color: 'var(--text-muted)' }}>01.</div>
              <h3 style={{ fontSize: '1.2rem', fontWeight: 700, color: 'var(--text-primary)', textTransform: 'uppercase', margin: 0 }}>Patient Portal</h3>
              <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem', lineHeight: 1.6, margin: 0 }}>Track claims in real-time, understand fraud flags, and submit evidence directly.</p>
              <button onClick={goToLogin} style={{ marginTop: 'auto', background: 'transparent', border: 'none', color: 'var(--accent-primary)', fontWeight: 700, textAlign: 'left', cursor: 'pointer', padding: 0 }}>READ MORE →</button>
            </div>
            {/* Card 2 */}
            <div style={{ background: '#f8fafc', padding: '2.5rem', border: '1px solid var(--border)', display: 'flex', flexDirection: 'column', gap: '1rem', borderTop: '4px solid var(--accent-secondary)' }}>
              <div style={{ fontSize: '2rem', fontWeight: 300, color: 'var(--text-muted)' }}>02.</div>
              <h3 style={{ fontSize: '1.2rem', fontWeight: 700, color: 'var(--text-primary)', textTransform: 'uppercase', margin: 0 }}>Hospital Provider</h3>
              <p style={{ color: 'var(--text-secondary)', fontSize: '0.9rem', lineHeight: 1.6, margin: 0 }}>Submit bills to the ledger and manage patient claims with cryptographically verified trust.</p>
              <button onClick={goToLogin} style={{ marginTop: 'auto', background: 'transparent', border: 'none', color: 'var(--accent-secondary)', fontWeight: 700, textAlign: 'left', cursor: 'pointer', padding: 0 }}>READ MORE →</button>
            </div>
            {/* Card 3 */}
            <div style={{ background: 'var(--accent-primary)', padding: '2.5rem', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
              <div style={{ fontSize: '2rem', fontWeight: 300, color: 'rgba(255,255,255,0.6)' }}>03.</div>
              <h3 style={{ fontSize: '1.2rem', fontWeight: 700, color: '#fff', textTransform: 'uppercase', margin: 0 }}>Insurer Access</h3>
              <p style={{ color: 'rgba(255,255,255,0.9)', fontSize: '0.9rem', lineHeight: 1.6, margin: 0 }}>Adjudicate claims with confidence using our instant fraud detection ledger.</p>
              <button onClick={goToLogin} style={{ marginTop: 'auto', background: 'transparent', border: 'none', color: '#fff', fontWeight: 700, textAlign: 'left', cursor: 'pointer', padding: 0 }}>READ MORE →</button>
            </div>
          </div>
        </div>
      </section>

      {/* ════════════════════════════════════════
          STATS BAR
      ════════════════════════════════════════ */}
      <section
        style={{
          background: theme === 'dark' ? 'rgba(37,194,161,0.06)' : 'rgba(37,194,161,0.03)',
          borderTop: '1px solid var(--border)',
          borderBottom: '1px solid var(--border)',
          padding: '2.5rem 2rem',
        }}
      >
        <div
          style={{
            maxWidth: '1440px',
            margin: '0 auto',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit,minmax(180px,1fr))',
            gap: '1.5rem',
          }}
        >
          {stats.map(({ value, suffix, label, accent }) => (
            <div key={label} style={{ textAlign: 'center' }}>
              <div
                style={{
                  fontSize: '2.4rem',
                  fontWeight: 900,
                  letterSpacing: '-0.04em',
                  color: accent,
                  lineHeight: 1,
                  fontFamily: 'JetBrains Mono,monospace',
                }}
              >
                <AnimatedCounter end={value} suffix={suffix} />
              </div>
              <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: '0.4rem', fontWeight: 600 }}>
                {label}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* ════════════════════════════════════════
          FEATURES
      ════════════════════════════════════════ */}
      <section id="features" style={{ padding: '5rem 2rem' }}>
        <div style={{ maxWidth: '1440px', margin: '0 auto' }}>
          <div style={{ textAlign: 'center', marginBottom: '3.5rem' }}>
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '0.4rem',
                padding: '0.35rem 0.9rem',
                borderRadius: '999px',
                background: 'rgba(37,194,161,0.1)',
                border: '1px solid rgba(37,194,161,0.3)',
                fontSize: '0.72rem',
                fontWeight: 700,
                color: 'var(--accent-primary)',
                letterSpacing: '0.07em',
                textTransform: 'uppercase',
                marginBottom: '1.25rem',
              }}
            >
              <Zap style={{ width: '12px', height: '12px' }} />
              Core Capabilities
            </div>
            <h2
              style={{
                fontSize: 'clamp(1.8rem, 4vw, 2.6rem)',
                fontWeight: 900,
                letterSpacing: '-0.03em',
                color: 'var(--text-primary)',
                margin: '0 0 1rem',
              }}
            >
              Built for Trust at Every Layer
            </h2>
            <p style={{ fontSize: '1rem', color: 'var(--text-secondary)', maxWidth: '780px', margin: '0 auto', lineHeight: 1.65 }}>
              From cryptographic hashing to real-time WebSocket alerts, every feature is engineered to eliminate healthcare billing fraud.
            </p>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit,minmax(300px,1fr))',
              gap: '1.25rem',
            }}
          >
            {features.map((f, i) => (
              <FeatureCard key={f.title} {...f} delay={i * 80} />
            ))}
          </div>
        </div>
      </section>

      {/* ════════════════════════════════════════
          HOW IT WORKS
      ════════════════════════════════════════ */}
      <section
        id="how-it-works"
        style={{
          padding: '5rem 2rem',
          background: theme === 'dark' ? 'rgba(11,15,25,0.6)' : 'rgba(245,245,251,0.8)',
          borderTop: '1px solid var(--border)',
          borderBottom: '1px solid var(--border)',
        }}
      >
        <div style={{ maxWidth: '1440px', margin: '0 auto' }}>
          <div style={{ textAlign: 'center', marginBottom: '3.5rem' }}>
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '0.4rem',
                padding: '0.35rem 0.9rem',
                borderRadius: '999px',
                background: 'rgba(14,165,233,0.1)',
                border: '1px solid rgba(14,165,233,0.3)',
                fontSize: '0.72rem',
                fontWeight: 700,
                color: '#38bdf8',
                letterSpacing: '0.07em',
                textTransform: 'uppercase',
                marginBottom: '1.25rem',
              }}
            >
              <Activity style={{ width: '12px', height: '12px' }} />
              The Process
            </div>
            <h2
              style={{
                fontSize: 'clamp(1.8rem, 4vw, 2.6rem)',
                fontWeight: 900,
                letterSpacing: '-0.03em',
                color: 'var(--text-primary)',
                margin: '0 0 1rem',
              }}
            >
              How MediVerify Works
            </h2>
            <p style={{ fontSize: '1rem', color: 'var(--text-secondary)', maxWidth: '680px', margin: '0 auto', lineHeight: 1.65 }}>
              A four-step cryptographic pipeline from bill submission to claim decision.
            </p>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit,minmax(280px,1fr))',
              gap: '2.5rem 2rem',
            }}
          >
            {steps.map((s) => (
              <StepCard key={s.step} {...s} />
            ))}
          </div>

          {/* Integrity guarantee callout */}
          <div
            style={{
              marginTop: '3rem',
              padding: '1.75rem 2rem',
              borderRadius: '16px',
              background: 'linear-gradient(135deg,rgba(239,68,68,0.08),rgba(239,68,68,0.04))',
              border: '1px solid rgba(239,68,68,0.25)',
              display: 'flex',
              gap: '1rem',
              alignItems: 'flex-start',
            }}
          >
            <AlertTriangle style={{ width: '22px', height: '22px', color: '#f87171', flexShrink: 0, marginTop: '2px' }} />
            <div>
              <div style={{ fontSize: '0.95rem', fontWeight: 700, color: '#f87171', marginBottom: '0.4rem' }}>
                Tamper-Evident by Design
              </div>
              <p style={{ fontSize: '0.85rem', color: 'var(--text-secondary)', lineHeight: 1.65, margin: 0 }}>
                Modifying any stored bill changes its SHA-256 hash, which immediately breaks the chain link to the next
                block. The integrity scanner surfaces the exact tampered block(s) in seconds, preventing fraudulent
                claims from ever being approved.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* ════════════════════════════════════════
          PORTALS / ROLES
      ════════════════════════════════════════ */}
      <section id="portals" style={{ padding: '5rem 2rem' }}>
        <div style={{ maxWidth: '1440px', margin: '0 auto' }}>
          <div style={{ textAlign: 'center', marginBottom: '3.5rem' }}>
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '0.4rem',
                padding: '0.35rem 0.9rem',
                borderRadius: '999px',
                background: 'rgba(16,185,129,0.1)',
                border: '1px solid rgba(16,185,129,0.3)',
                fontSize: '0.72rem',
                fontWeight: 700,
                color: '#34d399',
                letterSpacing: '0.07em',
                textTransform: 'uppercase',
                marginBottom: '1.25rem',
              }}
            >
              <Users style={{ width: '12px', height: '12px' }} />
              Multi-Stakeholder
            </div>
            <h2
              style={{
                fontSize: 'clamp(1.8rem, 4vw, 2.6rem)',
                fontWeight: 900,
                letterSpacing: '-0.03em',
                color: 'var(--text-primary)',
                margin: '0 0 1rem',
              }}
            >
              A Portal for Every Role
            </h2>
            <p style={{ fontSize: '1rem', color: 'var(--text-secondary)', maxWidth: '680px', margin: '0 auto', lineHeight: 1.65 }}>
              Purpose-built dashboards ensure each stakeholder sees exactly what they need — no more, no less.
            </p>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit,minmax(240px,1fr))',
              gap: '1.25rem',
            }}
          >
            {roles.map((r) => (
              <RoleCard key={r.role} {...r} onLogin={goToLogin} />
            ))}
          </div>
        </div>
      </section>

      {/* ════════════════════════════════════════
          FINAL CTA
      ════════════════════════════════════════ */}
      <section
        style={{
          padding: '5rem 2rem',
          background: 'linear-gradient(135deg,rgba(37,194,161,0.12) 0%,rgba(37,194,161,0.06) 50%,rgba(14,165,233,0.06) 100%)',
          borderTop: '1px solid rgba(37,194,161,0.2)',
          textAlign: 'center',
          position: 'relative',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            position: 'absolute',
            inset: 0,
            background: 'radial-gradient(farthest-corner at 50% 50%,rgba(37,194,161,0.08),transparent 70%)',
            pointerEvents: 'none',
          }}
        />
        <div style={{ position: 'relative', zIndex: 1, maxWidth: '640px', margin: '0 auto' }}>
          <div
            style={{
              width: '72px',
              height: '72px',
              borderRadius: '20px',
              background: 'linear-gradient(135deg,rgba(37,194,161,0.28),rgba(37,194,161,0.15))',
              border: '1px solid rgba(37,194,161,0.45)',
              boxShadow: '0 0 40px rgba(37,194,161,0.28)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--accent-primary)',
              margin: '0 auto 1.75rem',
            }}
          >
            <ShieldCheck style={{ width: '34px', height: '34px' }} />
          </div>
          <h2
            style={{
              fontSize: 'clamp(1.8rem, 4vw, 2.6rem)',
              fontWeight: 900,
              letterSpacing: '-0.03em',
              color: 'var(--text-primary)',
              marginBottom: '1rem',
            }}
          >
            Ready to Eliminate Billing Fraud?
          </h2>
          <p style={{ fontSize: '1.05rem', color: 'var(--text-secondary)', marginBottom: '2rem', lineHeight: 1.65 }}>
            Join patients, hospitals, and insurers who trust MediVerify's blockchain ledger to keep
            every bill cryptographically honest.
          </p>
          <button
            id="cta-login-btn"
            onClick={goToLogin}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '0.65rem',
              padding: '1rem 2.5rem',
              borderRadius: '14px',
              background: 'var(--accent-primary)',
              color: '#fff',
              fontSize: '1.05rem',
              fontWeight: 700,
              cursor: 'pointer',
              border: 'none',
              boxShadow: '0 8px 32px rgba(37,194,161,0.48), inset 0 1px 0 rgba(255,255,255,0.15)',
              transition: 'all 0.2s ease',
            }}
            onMouseEnter={(e) => {
              (e.currentTarget as HTMLButtonElement).style.transform = 'translateY(-3px) scale(1.02)';
              (e.currentTarget as HTMLButtonElement).style.boxShadow = '0 14px 42px rgba(37,194,161,0.58), inset 0 1px 0 rgba(255,255,255,0.15)';
            }}
            onMouseLeave={(e) => {
              (e.currentTarget as HTMLButtonElement).style.transform = 'translateY(0) scale(1)';
              (e.currentTarget as HTMLButtonElement).style.boxShadow = '0 8px 32px rgba(37,194,161,0.48), inset 0 1px 0 rgba(255,255,255,0.15)';
            }}
          >
            Launch Portal
            <ArrowRight style={{ width: '20px', height: '20px' }} />
          </button>
          <p style={{ marginTop: '1.25rem', fontSize: '0.78rem', color: 'var(--text-muted)' }}>
            No credit card required · Sandbox demo available
          </p>
        </div>
      </section>

      {/* ════════════════════════════════════════
          FOOTER
      ════════════════════════════════════════ */}
      <footer
        style={{
          borderTop: '1px solid var(--border)',
          padding: '1.5rem 2rem',
          background: theme === 'dark' ? 'rgba(11,15,25,0.6)' : 'rgba(255,255,255,0.7)',
          display: 'flex',
          flexWrap: 'wrap',
          gap: '1rem',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.55rem' }}>
          <ShieldCheck style={{ width: '16px', height: '16px', color: '#a78bfa' }} />
          <span style={{ fontSize: '0.8rem', fontWeight: 700, color: 'var(--text-secondary)' }}>
            MediVerify
          </span>
          <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
            · © 2026 All rights reserved
          </span>
        </div>
        <div style={{ display: 'flex', gap: '1.5rem', flexWrap: 'wrap' }}>
          {['Privacy Policy', 'Terms of Service', 'API Docs'].map((link) => (
            <a
              key={link}
              href="#"
              style={{
                fontSize: '0.78rem',
                color: 'var(--text-muted)',
                textDecoration: 'none',
                transition: 'color 0.15s ease',
              }}
              onMouseEnter={(e) => ((e.currentTarget as HTMLAnchorElement).style.color = '#a78bfa')}
              onMouseLeave={(e) => ((e.currentTarget as HTMLAnchorElement).style.color = 'var(--text-muted)')}
            >
              {link}
            </a>
          ))}
        </div>
        <div
          style={{
            fontSize: '0.72rem',
            color: 'var(--text-muted)',
            fontFamily: 'JetBrains Mono,monospace',
          }}
        >
          PostgreSQL · SHA-256 · FastAPI · React
        </div>
      </footer>
    </div>
  );
};

export default LandingPage;

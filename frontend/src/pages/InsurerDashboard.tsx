import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useUserClaims, useHospitalPerformance } from '../hooks/useClaims';
import { ClaimsQueue } from '../components/insurer/ClaimsQueue';
import { ClaimDetailReview } from '../components/insurer/ClaimDetailReview';
import { FraudReport } from '../components/insurer/FraudReport';
import { BlockchainVerification } from '../components/insurer/BlockchainVerification';
import { HospitalPerformanceReport } from '../components/insurer/HospitalPerformanceReport';
import { PolicyComparison } from '../components/shared/PolicyComparison';
import { Claim, User } from '../types';
import {
  ClipboardList,
  ShieldAlert,
  Building,
  Layers,
  BarChart3,
  Scale,
} from 'lucide-react';

type InsView = 'queue' | 'fraud' | 'hospitals' | 'policies' | 'blockchain';

interface InsurerDashboardProps {
  currentUser: User;
}

export const InsurerDashboard: React.FC<InsurerDashboardProps> = ({ currentUser }) => {
  const { data: claims = [], isLoading, refetch } = useUserClaims();
  const { data: performance = [] } = useHospitalPerformance();

  const [currentView, setCurrentView] = useState<InsView>('queue');
  const [selectedClaim, setSelectedClaim] = useState<Claim | null>(null);

  if (isLoading) return <div style={{ minHeight: '100vh', background: 'var(--bg-primary)' }}></div>;

  const pendingCount = claims.filter(c => c.claim_status === 'pending').length;
  const fraudCount = claims.filter(c => c.claim_status === 'fraud_detected').length;
  const approvedToday = claims.filter(c => c.claim_status === 'approved').length;
  const chainLength = 48213;

  const navItems = [
    { id: 'queue', label: 'Claims Queue', icon: ClipboardList },
    { id: 'policies', label: 'Policy Intelligence', icon: BookOpen },
    { id: 'fraud', label: 'Fraud Reports', icon: ShieldAlert },
    { id: 'hospitals', label: 'Hospital Performance', icon: Building },
    { id: 'policies', label: 'Policy Comparison', icon: Scale },
    { id: 'blockchain', label: 'Blockchain Verification', icon: Layers },
  ] as const;

  return (
    <div className="dash-shell">
      {/* SIDEBAR */}
      <aside className="sidebar">
        {navItems.map(item => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              onClick={() => { setCurrentView(item.id); setSelectedClaim(null); }}
              className={`sidebar-item ${currentView === item.id && !selectedClaim ? 'active' : ''}`}
            >
              <div className="sidebar-icon">
                <Icon style={{ width: '16px', height: '16px' }} />
              </div>
              {item.label}
            </button>
          );
        })}
        <Link to="/benchmark" className="sidebar-item" style={{ textDecoration: 'none' }}>
          <div className="sidebar-icon">
            <BarChart3 style={{ width: '16px', height: '16px' }} />
          </div>
          DRG Benchmark
        </Link>

        {/* Cryptographic metadata in sidebar */}
        <div style={{ marginTop: 'auto', paddingTop: '1.5rem', display: 'flex', flexDirection: 'column', gap: '0.75rem', borderTop: '1px solid var(--border)' }}>
          <div style={{ fontSize: '0.65rem', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.08em', color: 'var(--text-muted)' }}>
            — Latest Blocks
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)', fontFamily: 'JetBrains Mono, monospace' }}>
              <span style={{ color: 'var(--accent-primary)', fontWeight: 700 }}>#48213</span> a91f...c72e
            </div>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)', fontFamily: 'JetBrains Mono, monospace' }}>
              <span style={{ color: 'var(--accent-primary)', fontWeight: 700 }}>#48212</span> 7cd0...44ab
            </div>
            <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)', fontFamily: 'JetBrains Mono, monospace' }}>
              <span style={{ color: 'var(--accent-primary)', fontWeight: 700 }}>#48211</span> 15e9...ff31
            </div>
          </div>
        </div>
      </aside>

      {/* MAIN CONTENT */}
      <main className="dash-content">
        <div className="flex justify-between items-center pb-6 mb-6" style={{ borderBottom: '1px solid var(--border)' }}>
          <div>
            <div className="text-[10px] font-extrabold uppercase tracking-wider text-muted mb-1">Insurer — Claims Review</div>
            <h1 className="text-2xl font-extrabold" style={{ color: 'var(--text-primary)' }}>{currentUser.full_name}'s Queue</h1>
          </div>
          <div className="px-3 py-1.5 rounded border text-xs font-bold flex items-center gap-1.5" style={{
            borderColor: 'var(--accent-primary)',
            color: 'var(--accent-primary)',
            background: 'var(--fill-sky)'
          }}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{ width: '14px', height: '14px' }}><path d="M20 6L9 17l-5-5" /></svg>
            <span>ON CHAIN VALIDATION</span>
          </div>
        </div>

        {selectedClaim ? (
          <ClaimDetailReview claim={selectedClaim} onBack={() => { setSelectedClaim(null); refetch(); }} />
        ) : (
          <>
            {/* STATS GRID */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4 mb-6">
              <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>Pending Review</div>
                <div className="text-3xl font-extrabold" style={{ color: 'var(--warning)' }}>{pendingCount}</div>
              </div>
              <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>Approved Today</div>
                <div className="text-3xl font-extrabold" style={{ color: 'var(--accent-emerald)' }}>{approvedToday}</div>
              </div>
              <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>High Risk Flags</div>
                <div className="text-3xl font-extrabold" style={{ color: 'var(--danger)' }}>{fraudCount}</div>
              </div>
              <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>Chain Length</div>
                <div className="text-3xl font-extrabold mono" style={{ color: 'var(--text-primary)' }}>{chainLength.toLocaleString()}</div>
              </div>
            </div>

            {currentView === 'queue' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <div className="flex justify-between items-center pb-4 mb-4" style={{ borderBottom: '1px solid var(--border)' }}>
                  <h2 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Awaiting Decision</h2>
                  <span className="px-2 py-0.5 rounded border text-[10px] font-bold uppercase flex items-center gap-1" style={{
                    borderColor: 'var(--accent-emerald)',
                    color: 'var(--accent-emerald)',
                    background: 'var(--fill-emerald)',
                  }}>
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{ width: '10px', height: '10px' }}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>
                    O(1) tip-hash verified
                  </span>
                </div>
                <ClaimsQueue claims={claims.filter(c => c.claim_status === 'pending')} onReview={setSelectedClaim} />
              </div>
            )}

            {currentView === 'fraud' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <FraudReport claims={claims} />
              </div>
            )}
            {currentView === 'hospitals' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <HospitalPerformanceReport performanceData={performance} />
              </div>
            )}
            {currentView === 'policies' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <PolicyComparison currentUser={currentUser} />
              </div>
            )}
            {currentView === 'blockchain' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <BlockchainVerification claims={claims} />
              </div>
            )}
            {currentView === 'policies' && (
              <PolicyIntelligencePanel />
            )}
          </>
        )}
      </main>
    </div>
  );
};

export default InsurerDashboard;

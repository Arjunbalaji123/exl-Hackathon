import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  useUserClaims, useUsers, usePricingList,
  useVerifyHospital, useUpdateUserRole, useAuditLogs
} from '../hooks/useClaims';
import { UserManagement } from '../components/admin/UserManagement';
import { VerificationQueue } from '../components/admin/VerificationQueue';
import { FraudCaseInvestigation } from '../components/admin/FraudCaseInvestigation';
import { SystemAnalytics } from '../components/admin/SystemAnalytics';
import { StandardPricingManager } from '../components/admin/StandardPricingManager';
import { ActivityLog } from '../components/admin/ActivityLog';
import { PolicyIntelligencePanel } from '../components/policy/PolicyIntelligencePanel';
import { MRFIngestion } from '../components/admin/MRFIngestion';
import { PolicyComparison } from '../components/shared/PolicyComparison';
import { Claim, User } from '../types';
import {
  LayoutDashboard,
  Activity,
  Users,
  ShieldCheck,
  DollarSign,
  FileText,
  BarChart3,
  BookOpen,
  Database,
  Scale,
} from 'lucide-react';

type AdminTab = 'overview' | 'users' | 'verifications' | 'pricing' | 'logs' | 'analytics' | 'policies';
type AdminTab = 'overview' | 'users' | 'verifications' | 'pricing' | 'logs' | 'analytics' | 'mrf' | 'policies';

interface AdminDashboardProps {
  currentUser: User;
}

export const AdminDashboard: React.FC<AdminDashboardProps> = ({ currentUser }) => {
  const { data: claims = [], isLoading, refetch: refetchClaims } = useUserClaims();
  const { data: users = [], refetch: refetchUsers } = useUsers();
  const { data: pricing = [] } = usePricingList();
  const { data: logs = [] } = useAuditLogs();

  const verifyHospitalMutation = useVerifyHospital();
  const updateRoleMutation = useUpdateUserRole();

  const [activeTab, setActiveTab] = useState<AdminTab>('overview');
  const [investigatingClaim, setInvestigatingClaim] = useState<Claim | null>(null);

  if (isLoading) return <div style={{ minHeight: '100vh', background: 'var(--bg-primary)' }}></div>;

  const pendingHospitals = users.filter(u => u.user_type === 'hospital' && !u.is_verified);
  const recentFraudCases = claims.filter(c => c.claim_status === 'fraud_detected' || c.fraud_score > 0.6);

  const navItems = [
    { id: 'overview', label: 'Control Center', icon: LayoutDashboard },
    { id: 'policies', label: 'Policy Intelligence', icon: BookOpen },
    { id: 'analytics', label: 'System Analytics', icon: Activity },
    { id: 'users', label: 'User Nodes', icon: Users },
    { id: 'verifications', label: 'Verification Queue', icon: ShieldCheck },
    { id: 'pricing', label: 'Code Pricing', icon: DollarSign },
    { id: 'mrf', label: 'MRF Ingestion', icon: Database },
    { id: 'policies', label: 'Policy Comparison', icon: Scale },
    { id: 'logs', label: 'Audit Trail', icon: FileText },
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
              onClick={() => { setActiveTab(item.id); setInvestigatingClaim(null); }}
              className={`sidebar-item ${activeTab === item.id && !investigatingClaim ? 'active' : ''}`}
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
            <div className="text-[10px] font-extrabold uppercase tracking-wider text-muted mb-1">System Administration</div>
            <h1 className="text-2xl font-extrabold" style={{ color: 'var(--text-primary)' }}>{currentUser.full_name}'s Control Center</h1>
          </div>
          <div className="px-3 py-1.5 rounded border text-xs font-bold flex items-center gap-1.5" style={{
            borderColor: 'var(--accent-primary)',
            color: 'var(--accent-primary)',
            background: 'var(--fill-violet)'
          }}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{ width: '14px', height: '14px' }}><path d="M20 6L9 17l-5-5" /></svg>
            <span>ROOT ACTIVE</span>
          </div>
        </div>

        {investigatingClaim ? (
          <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
            <FraudCaseInvestigation claim={investigatingClaim} onBack={() => { setInvestigatingClaim(null); refetchClaims(); }} />
          </div>
        ) : (
          <>
            {activeTab === 'overview' && (
              <>
                {/* STATS GRID */}
                <div className="grid grid-cols-1 md:grid-cols-4 gap-4 mb-6">
                  <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                    <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>Network Nodes</div>
                    <div className="text-3xl font-extrabold" style={{ color: 'var(--text-primary)' }}>{users.length}</div>
                  </div>
                  <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                    <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>Total Ledgers</div>
                    <div className="text-3xl font-extrabold" style={{ color: 'var(--text-primary)' }}>{claims.length}</div>
                  </div>
                  <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                    <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>Pending Accreditations</div>
                    <div className="text-3xl font-extrabold" style={{ color: 'var(--warning)' }}>{pendingHospitals.length}</div>
                  </div>
                  <div className="p-5 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                    <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>High Risk Cases</div>
                    <div className="text-3xl font-extrabold" style={{ color: 'var(--danger)' }}>{recentFraudCases.length}</div>
                  </div>
                </div>

                {/* RECENT FRAUD CASES PANEL */}
                <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                  <div className="pb-4 mb-4" style={{ borderBottom: '1px solid var(--border)' }}>
                    <h2 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Urgent Audits</h2>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="pro-table w-full">
                      <thead>
                        <tr>
                          <th>Claim ID</th>
                          <th>Risk Score</th>
                          <th>Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {recentFraudCases.length === 0 ? (
                          <tr><td colSpan={3} style={{ textAlign: 'center', padding: '20px', color: 'var(--text-muted)' }}>No urgent cases.</td></tr>
                        ) : (
                          recentFraudCases.slice(0, 5).map(claim => (
                            <tr key={claim.claim_id}>
                              <td><span className="mono" style={{ fontSize: '0.85rem', fontWeight: 600, color: 'var(--text-primary)' }}>{claim.claim_number}</span></td>
                              <td>
                                <span className="mono font-bold" style={{ color: claim.fraud_score > 0.8 ? 'var(--danger)' : 'var(--warning)' }}>
                                  {Math.round(claim.fraud_score * 100)}/100
                                </span>
                              </td>
                              <td>
                                <button
                                  className="px-3 py-1.5 text-xs font-bold rounded border cursor-pointer transition-all"
                                  onClick={() => setInvestigatingClaim(claim)}
                                  style={{
                                    borderColor: 'var(--danger)',
                                    background: 'transparent',
                                    color: 'var(--danger)',
                                  }}
                                  onMouseEnter={e => {
                                    (e.currentTarget as HTMLButtonElement).style.background = 'rgba(239, 68, 68, 0.08)';
                                  }}
                                  onMouseLeave={e => {
                                    (e.currentTarget as HTMLButtonElement).style.background = 'transparent';
                                  }}
                                >
                                  Investigate
                                </button>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}

            {activeTab === 'analytics' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <SystemAnalytics />
              </div>
            )}
            {activeTab === 'users' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <UserManagement users={users} onUpdateRole={async (id, role) => { await updateRoleMutation.mutateAsync({ userId: id, newRole: role }); refetchUsers(); }} onToggleVerification={async (id, status) => { await verifyHospitalMutation.mutateAsync({ hospitalId: id, isVerified: status }); refetchUsers(); }} />
              </div>
            )}
            {activeTab === 'verifications' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <VerificationQueue pendingHospitals={users.filter(u => u.user_type === 'hospital' && !u.is_verified)} onApproveHospital={async (id) => { await verifyHospitalMutation.mutateAsync({ hospitalId: id, isVerified: true }); refetchUsers(); }} />
              </div>
            )}
            {activeTab === 'pricing' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <StandardPricingManager pricing={pricing} />
              </div>
            )}
            {activeTab === 'mrf' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <MRFIngestion />
              </div>
            )}
            {activeTab === 'policies' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <PolicyComparison currentUser={currentUser} />
              </div>
            )}
            {activeTab === 'logs' && (
              <div className="p-6 rounded-lg border shadow-sm" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
                <ActivityLog logs={logs} />
              </div>
            )}
            {activeTab === 'policies' && (
              <PolicyIntelligencePanel />
            )}
          </>
        )}
      </main>
    </div>
  );
};

export default AdminDashboard;

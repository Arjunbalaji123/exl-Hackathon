import axios from 'axios';
import {
  User,
  Claim,
  PricingItem,
  HospitalPerformanceRow,
  AuditEvent,
  AddBillResponse,
  LedgerAuditResponse,
  LedgerVerifyResponse,
  DeepAuditResponse,
} from '../types';

// In development, use relative URLs so the Vite proxy handles requests (no CORS).
// In production, set VITE_BACKEND_URL to the deployed backend base URL.
const ROOT_URL = import.meta.env.VITE_BACKEND_URL || '';
const API_URL = `${ROOT_URL}/api`;

// ── Authenticated instance for /api/* routes ──────────────────────────────
export const api = axios.create({
  baseURL: API_URL,
  headers: { 'Content-Type': 'application/json' },
});

// ── Authenticated instance for /ledger/* and /audit/* routes ─────────────
// These sit outside the /api prefix but on the same server, so they need
// their own base-URL instance. The JWT interceptor is attached identically.
const ledgerApi = axios.create({
  baseURL: ROOT_URL,
  headers: { 'Content-Type': 'application/json' },
});

// Shared JWT interceptor — reused for both instances
const jwtInterceptor = (config: any) => {
  const token = localStorage.getItem('token');
  if (token && config.headers) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
};
const jwtErrorHandler = (error: any) => Promise.reject(error);

api.interceptors.request.use(jwtInterceptor, jwtErrorHandler);
ledgerApi.interceptors.request.use(jwtInterceptor, jwtErrorHandler);

const clearSessionStorage = () => {
  localStorage.removeItem('token');
  localStorage.removeItem('user');
};

const handleUnauthorized = (error: any) => {
  const status = error?.response?.status;
  const reqUrl = String(error?.config?.url || '');
  const isAuthAttempt = reqUrl.includes('/auth/login') || reqUrl.includes('/auth/register');
  if (status === 401 && !isAuthAttempt) {
    clearSessionStorage();
    window.dispatchEvent(new CustomEvent('auth-expired'));
  }
  return Promise.reject(error);
};

api.interceptors.response.use((r) => r, handleUnauthorized);
ledgerApi.interceptors.response.use((r) => r, handleUnauthorized);

// ─────────────────────────────────────────────────────────────────────────────
// Auth Service
// ─────────────────────────────────────────────────────────────────────────────
export const authService = {
  async login(
    email: string,
    password: string,
    userType: User['user_type']
  ): Promise<{ success: boolean; token: string; user_id: string; email: string; user_type: User['user_type']; full_name: string; is_verified: boolean }> {
    // Never carry over a previous session during a new login attempt
    clearSessionStorage();
    const res = await api.post('/auth/login', {
      email: email.trim(),
      password,
      user_type: userType,
    });
    // Only trust and store identity returned by the backend after strict verification
    if (!res.data?.token || res.data?.user_type !== userType) {
      clearSessionStorage();
      throw new Error('Invalid credentials or access not permitted for this login portal.');
    }
    localStorage.setItem('token', res.data.token);
    localStorage.setItem('user', JSON.stringify({
      user_id: res.data.user_id,
      email: res.data.email,
      user_type: res.data.user_type,
      full_name: res.data.full_name,
      is_verified: res.data.is_verified,
    }));
    return res.data;
  },

  async register(email: string, password: string, user_type: string, full_name: string): Promise<any> {
    clearSessionStorage();
    const res = await api.post('/auth/register', { email: email.trim(), password, user_type, full_name: full_name.trim() });
    localStorage.setItem('token', res.data.token);
    localStorage.setItem('user', JSON.stringify({
      user_id: res.data.user_id,
      email: res.data.email,
      user_type: res.data.user_type,
      full_name: res.data.full_name,
      is_verified: res.data.is_verified,
    }));
    return res.data;
  },

  async verifySession(): Promise<User | null> {
    const token = localStorage.getItem('token');
    if (!token) {
      clearSessionStorage();
      return null;
    }
    try {
      const res = await api.get<User>('/auth/me');
      const authoritativeUser: User = {
        user_id: res.data.user_id,
        email: res.data.email,
        user_type: res.data.user_type,
        full_name: res.data.full_name,
        is_verified: res.data.is_verified,
      };
      // Overwrite any tampered localStorage role with authoritative DB record
      localStorage.setItem('user', JSON.stringify(authoritativeUser));
      return authoritativeUser;
    } catch {
      clearSessionStorage();
      return null;
    }
  },

  async logout() {
    const token = localStorage.getItem('token');
    try {
      if (token) {
        await api.post('/auth/logout', {});
      }
    } catch {
      // Best-effort server-side revocation; always clear local session
    } finally {
      clearSessionStorage();
    }
  },

  getCurrentUser(): User | null {
    const token = localStorage.getItem('token');
    const userStr = localStorage.getItem('user');
    if (!token || !userStr) return null;
    try {
      return JSON.parse(userStr);
    } catch {
      clearSessionStorage();
      return null;
    }
  },

  async getAllUsers(): Promise<User[]> {
    const res = await api.get('/users');
    return res.data.users || [];
  },

  async getHospitals(): Promise<User[]> {
    const res = await api.get('/hospitals');
    return res.data.users || [];
  },

  async verifyHospital(hospitalId: string, isVerified: boolean): Promise<any> {
    const res = await api.post('/hospitals/verify', { hospital_id: hospitalId, is_verified: isVerified });
    return res.data;
  },

  async updateUserRole(userId: string, newRole: string): Promise<any> {
    const res = await api.post('/users/role', { user_id: userId, user_type: newRole });
    return res.data;
  }
};

// ─────────────────────────────────────────────────────────────────────────────
// Claims Service
// ─────────────────────────────────────────────────────────────────────────────
export const claimsService = {
  async submitClaim(claimData: { patient_id: string; hospital_id: string; total_amount: number; bill_items: any[] }): Promise<any> {
    const res = await api.post('/claims/submit', claimData);
    return res.data;
  },

  async getUserClaims(): Promise<Claim[]> {
    const res = await api.get('/claims/user');
    return res.data;
  },

  async getClaimDetails(claimId: string): Promise<Claim> {
    const res = await api.get(`/claims/${claimId}`);
    return res.data;
  },

  async approveClaim(claimId: string): Promise<any> {
    const res = await api.post('/claims/approve', { claim_id: claimId });
    return res.data;
  },

  async rejectClaim(claimId: string, reason: string): Promise<any> {
    const res = await api.post('/claims/reject', { claim_id: claimId, rejection_reason: reason });
    return res.data;
  },

  async submitEvidence(claimId: string, itemId: number, evidence: string): Promise<any> {
    const res = await api.post(`/claims/${claimId}/evidence`, { item_id: itemId, evidence });
    return res.data;
  },

  async getPricingList(): Promise<PricingItem[]> {
    const res = await api.get('/claims/pricing/list');
    return res.data;
  },

  async updatePricingItem(id: number, standardPrice: number): Promise<any> {
    const res = await api.post('/claims/pricing/update', { id, standard_price: standardPrice });
    return res.data;
  },

  async getHospitalPerformance(): Promise<HospitalPerformanceRow[]> {
    const res = await api.get('/claims/hospitals/performance');
    return res.data;
  }
};

// ─────────────────────────────────────────────────────────────────────────────
// Ledger & Audit Service
// Uses `ledgerApi` (baseURL = ROOT_URL) — same JWT interceptor as `api`.
// No more repeated localStorage.getItem('token') in every method.
// ─────────────────────────────────────────────────────────────────────────────
export const ledgerService = {
  async addBillToLedger(bill: Record<string, unknown>): Promise<AddBillResponse> {
    const res = await ledgerApi.post('/ledger/add', { bill });
    return res.data;
  },

  async getLedgerOverview(): Promise<LedgerAuditResponse> {
    const res = await ledgerApi.get('/ledger/audit');
    return res.data;
  },

  async runDeepAudit(): Promise<DeepAuditResponse> {
    const res = await ledgerApi.get('/audit/report');
    return res.data;
  },

  async getAuditLogs(action?: string): Promise<AuditEvent[]> {
    const params = action ? { action } : {};
    const res = await ledgerApi.get('/audit/log', { params });
    // Backend returns { total: X, limit: Y, offset: Z, events: [...] }
    return res.data.events || [];
  },

  async verifyBlockHash(hash: string): Promise<LedgerVerifyResponse> {
    const res = await ledgerApi.get(`/ledger/verify/${hash}`);
    return res.data;
  }
};

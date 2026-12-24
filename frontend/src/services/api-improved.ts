/**
 * IMPROVED API Client with comprehensive error handling, retry logic, and timeouts
 *
 * Features:
 * - Automatic retry on network errors and 5xx responses
 * - Request timeout handling (30 seconds)
 * - Consistent error structure via APIError class
 * - JWT token management with auto-logout on 401
 * - Logging for debugging
 */

import axios, { AxiosError, AxiosInstance } from 'axios';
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

// ── Configuration ────────────────────────────────────────────────────────────
const ROOT_URL = import.meta.env.VITE_BACKEND_URL || '';
const API_URL = `${ROOT_URL}/api`;
const API_TIMEOUT = 30000; // 30 seconds
const MAX_RETRIES = 3;
const RETRY_DELAY = 1000; // 1 second

// ── Error handling ───────────────────────────────────────────────────────────

/**Custom error class for API errors with structured information.*/
export class APIError extends Error {
  constructor(
    public statusCode: number,
    message: string,
    public detail?: string,
  ) {
    super(message);
    this.name = 'APIError';
  }
}

/**Extract user-friendly error message from any error type.*/
export function getErrorMessage(error: unknown): string {
  if (error instanceof APIError) {
    return error.detail || error.message;
  }
  if (axios.isAxiosError(error)) {
    if (error.response?.data?.detail) {
      return error.response.data.detail;
    }
    if (error.response?.data?.error) {
      return error.response.data.error;
    }
    if (error.code === 'ECONNABORTED') {
      return 'Request timeout. Please check your connection and try again.';
    }
    if (error.code === 'ERR_NETWORK') {
      return 'Network error. Please check your connection.';
    }
    if (!error.response) {
      return `Network error: ${error.message}`;
    }
  }
  return error instanceof Error ? error.message : 'An unexpected error occurred';
}

/**Log debug info (only in development).*/
function debugLog(message: string, data?: any) {
  if (import.meta.env.DEV) {
    console.debug(`[API] ${message}`, data || '');
  }
}

// ── Axios instance factory ────────────────────────────────────────────────────

function createApiInstance(baseURL: string, name: string): AxiosInstance {
  const instance = axios.create({
    baseURL,
    headers: { 'Content-Type': 'application/json' },
    timeout: API_TIMEOUT,
  });

  // ── Request interceptor: attach JWT token ────────────────────────────────
  instance.interceptors.request.use((config) => {
    const token = localStorage.getItem('token');
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    debugLog(`[${name}] Request: ${config.method?.toUpperCase()} ${config.url}`);
    return config;
  });

  // ── Response interceptor: handle errors and retry ───────────────────────
  instance.interceptors.response.use(
    (response) => {
      debugLog(`[${name}] Response OK: ${response.status} ${response.config.url}`);
      return response;
    },
    async (error: AxiosError) => {
      const config = error.config as any;

      // Initialize retry counter
      if (!config || !config._retryCount) {
        config._retryCount = 0;
      }

      // Determine if we should retry
      const isRetryableError =
        !error.response || // Network error
        (error.response.status >= 500 && error.response.status < 600); // Server error

      const shouldRetry = isRetryableError && config._retryCount < MAX_RETRIES;

      if (shouldRetry) {
        config._retryCount += 1;
        const delay = RETRY_DELAY * config._retryCount;
        debugLog(
          `[${name}] Retrying ${config._retryCount}/${MAX_RETRIES} after ${delay}ms: ${error.message}`,
        );
        await new Promise((resolve) => setTimeout(resolve, delay));
        return instance(config);
      }

      // Handle 401 — clear auth and redirect to login
      if (error.response?.status === 401) {
        debugLog(`[${name}] Unauthorized (401) — clearing auth`);
        localStorage.removeItem('token');
        localStorage.removeItem('user');
        // Dispatch event so app can redirect to login
        window.dispatchEvent(
          new CustomEvent('auth-expired', { detail: 'Session expired' }),
        );
      }

      // Build and throw APIError
      const statusCode = error.response?.status || 0;
      const message = error.message || `HTTP ${statusCode}`;
      const detail = (error.response?.data as { detail?: string } | undefined)?.detail;

      debugLog(
        `[${name}] Error: ${statusCode} ${message}`,
        error.response?.data,
      );

      throw new APIError(statusCode, message, detail);
    },
  );

  return instance;
}

// ── Create API instances ──────────────────────────────────────────────────────
export const api = createApiInstance(API_URL, 'API');
export const ledgerApi = createApiInstance(ROOT_URL, 'LEDGER');

// ── Auth Service ──────────────────────────────────────────────────────────────

export const authService = {
  async login(
    email: string,
    password: string,
  ): Promise<{
    success: boolean;
    token: string;
    user_id: string;
    email: string;
    user_type: User['user_type'];
    full_name: string;
    is_verified: boolean;
  }> {
    try {
      const res = await api.post('/auth/login', { email, password });
      localStorage.setItem('token', res.data.token);
      localStorage.setItem(
        'user',
        JSON.stringify({
          user_id: res.data.user_id,
          email: res.data.email,
          user_type: res.data.user_type,
          full_name: res.data.full_name,
          is_verified: res.data.is_verified,
        }),
      );
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Login failed',
        getErrorMessage(error),
      );
    }
  },

  async register(
    email: string,
    password: string,
    user_type: string,
    full_name: string,
  ): Promise<any> {
    try {
      const res = await api.post('/auth/register', {
        email,
        password,
        user_type,
        full_name,
      });
      localStorage.setItem('token', res.data.token);
      localStorage.setItem(
        'user',
        JSON.stringify({
          user_id: res.data.user_id,
          email: res.data.email,
          user_type: res.data.user_type,
          full_name: res.data.full_name,
          is_verified: res.data.is_verified,
        }),
      );
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Registration failed',
        getErrorMessage(error),
      );
    }
  },

  logout() {
    localStorage.removeItem('token');
    localStorage.removeItem('user');
  },

  getCurrentUser(): User | null {
    const userStr = localStorage.getItem('user');
    if (!userStr) return null;
    try {
      return JSON.parse(userStr);
    } catch (error) {
      console.error('Failed to parse stored user:', error);
      return null;
    }
  },

  async getAllUsers(skip: number = 0, limit: number = 50): Promise<any> {
    try {
      const res = await api.get('/users', { params: { skip, limit } });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch users',
        getErrorMessage(error),
      );
    }
  },

  async getHospitals(skip: number = 0, limit: number = 50): Promise<any> {
    try {
      const res = await api.get('/hospitals', { params: { skip, limit } });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch hospitals',
        getErrorMessage(error),
      );
    }
  },

  async verifyHospital(hospitalId: string, isVerified: boolean): Promise<any> {
    try {
      const res = await api.post('/hospitals/verify', {
        hospital_id: hospitalId,
        is_verified: isVerified,
      });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to verify hospital',
        getErrorMessage(error),
      );
    }
  },

  async updateUserRole(userId: string, newRole: string): Promise<any> {
    try {
      const res = await api.post('/users/role', {
        user_id: userId,
        user_type: newRole,
      });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to update user role',
        getErrorMessage(error),
      );
    }
  },
};

// ── Claims Service ────────────────────────────────────────────────────────────

export const claimsService = {
  async submitClaim(claimData: {
    patient_id: string;
    hospital_id: string;
    total_amount: number;
    bill_items: any[];
  }): Promise<any> {
    try {
      const res = await api.post('/claims/submit', claimData);
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to submit claim',
        getErrorMessage(error),
      );
    }
  },

  async getUserClaims(): Promise<Claim[]> {
    try {
      const res = await api.get('/claims/user');
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch claims',
        getErrorMessage(error),
      );
    }
  },

  async getClaimDetails(claimId: string): Promise<Claim> {
    try {
      const res = await api.get(`/claims/${claimId}`);
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch claim details',
        getErrorMessage(error),
      );
    }
  },

  async approveClaim(claimId: string): Promise<any> {
    try {
      const res = await api.post('/claims/approve', { claim_id: claimId });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to approve claim',
        getErrorMessage(error),
      );
    }
  },

  async rejectClaim(claimId: string, reason: string): Promise<any> {
    try {
      const res = await api.post('/claims/reject', {
        claim_id: claimId,
        rejection_reason: reason,
      });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to reject claim',
        getErrorMessage(error),
      );
    }
  },

  async submitEvidence(
    claimId: string,
    itemId: number,
    evidence: string,
  ): Promise<any> {
    try {
      const res = await api.post(`/claims/${claimId}/evidence`, {
        item_id: itemId,
        evidence,
      });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to submit evidence',
        getErrorMessage(error),
      );
    }
  },

  async getPricingList(): Promise<PricingItem[]> {
    try {
      const res = await api.get('/claims/pricing/list');
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch pricing list',
        getErrorMessage(error),
      );
    }
  },

  async updatePricingItem(
    id: number,
    standardPrice: number,
  ): Promise<any> {
    try {
      const res = await api.post('/claims/pricing/update', {
        id,
        standard_price: standardPrice,
      });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to update pricing',
        getErrorMessage(error),
      );
    }
  },

  async getHospitalPerformance(): Promise<HospitalPerformanceRow[]> {
    try {
      const res = await api.get('/claims/hospitals/performance');
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch hospital performance',
        getErrorMessage(error),
      );
    }
  },
};

// ── Ledger & Audit Service ────────────────────────────────────────────────────

export const ledgerService = {
  async addBillToLedger(
    bill: Record<string, unknown>,
  ): Promise<AddBillResponse> {
    try {
      const res = await ledgerApi.post('/ledger/add', { bill });
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to add bill to ledger',
        getErrorMessage(error),
      );
    }
  },

  async getLedgerOverview(): Promise<LedgerAuditResponse> {
    try {
      const res = await ledgerApi.get('/ledger/audit');
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to audit ledger',
        getErrorMessage(error),
      );
    }
  },

  async runDeepAudit(): Promise<DeepAuditResponse> {
    try {
      const res = await ledgerApi.get('/audit/report');
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to run deep audit',
        getErrorMessage(error),
      );
    }
  },

  async getAuditLogs(action?: string): Promise<AuditEvent[]> {
    try {
      const params = action ? { action } : {};
      const res = await ledgerApi.get('/audit/log', { params });
      // Backend returns { total: X, limit: Y, offset: Z, events: [...] }
      return res.data.events || [];
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to fetch audit logs',
        getErrorMessage(error),
      );
    }
  },

  async verifyBlockHash(hash: string): Promise<LedgerVerifyResponse> {
    try {
      const res = await ledgerApi.get(`/ledger/verify/${hash}`);
      return res.data;
    } catch (error) {
      throw new APIError(
        error instanceof APIError ? error.statusCode : 500,
        'Failed to verify block hash',
        getErrorMessage(error),
      );
    }
  },
};

// ── WebSocket utilities ───────────────────────────────────────────────────────

export function createWebSocketUrl(path: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = ROOT_URL ? new URL(ROOT_URL).host : window.location.host;
  const token = localStorage.getItem('token');
  const query = token ? `?token=${encodeURIComponent(token)}` : '';
  return `${protocol}//${host}${path}${query}`;
}

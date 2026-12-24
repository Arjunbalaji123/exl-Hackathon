import React from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { LandingPage } from '../pages/LandingPage';
import { Login } from '../pages/Login';
import { PatientDashboard } from '../pages/PatientDashboard';
import { HospitalDashboard } from '../pages/HospitalDashboard';
import { InsurerDashboard } from '../pages/InsurerDashboard';
import { AdminDashboard } from '../pages/AdminDashboard';
import { DrgBenchmark } from '../pages/DrgBenchmark';
import { NotFound } from '../pages/NotFound';
import { User } from '../types';

// ─────────────────────────────────────────────────────────────────────────────
// ProtectedRoute
// Wraps a route that requires authentication. Redirects to /login if the user
// is not authenticated OR does not have the required role.
// ─────────────────────────────────────────────────────────────────────────────
interface ProtectedRouteProps {
  /** The role that is allowed to access this route. */
  allowedRole: User['user_type'];
  currentUser: User | null;
  children: React.ReactNode;
}

const ProtectedRoute: React.FC<ProtectedRouteProps> = ({ allowedRole, currentUser, children }) => {
  if (!currentUser || !localStorage.getItem('token')) {
    // Not authenticated → redirect to login
    return <Navigate to="/login" replace />;
  }

  if (currentUser.user_type !== allowedRole) {
    // Wrong role → send to their authoritative dashboard
    return <Navigate to={`/dashboard/${currentUser.user_type}`} replace />;
  }

  return <>{children}</>;
};

// ─────────────────────────────────────────────────────────────────────────────
// AppRouter
// Central route table. Import once into App.tsx.
// ─────────────────────────────────────────────────────────────────────────────
interface AppRouterProps {
  /** Authoritative backend-verified user (null when unauthenticated). */
  currentUser: User | null;
  /** Called when a user successfully logs in, so App can update its user state. */
  onLoginSuccess: () => void;
}

export const AppRouter: React.FC<AppRouterProps> = ({ currentUser, onLoginSuccess }) => {
  return (
    <Routes>
      {/* ── Public Routes ── */}
      <Route path="/" element={<LandingPage />} />
      <Route
        path="/login"
        element={<Login onLoginSuccess={onLoginSuccess} />}
      />

      {/* Public: figures come from public price files, with hospital names hidden */}
      <Route path="/benchmark" element={<DrgBenchmark />} />

      {/* ── Protected Dashboard Routes ── */}
      <Route
        path="/dashboard/patient"
        element={
          <ProtectedRoute allowedRole="patient" currentUser={currentUser}>
            <PatientDashboard currentUser={currentUser!} />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/hospital"
        element={
          <ProtectedRoute allowedRole="hospital" currentUser={currentUser}>
            <HospitalDashboard currentUser={currentUser!} />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/insurer"
        element={
          <ProtectedRoute allowedRole="insurer" currentUser={currentUser}>
            <InsurerDashboard currentUser={currentUser!} />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/admin"
        element={
          <ProtectedRoute allowedRole="admin" currentUser={currentUser}>
            <AdminDashboard currentUser={currentUser!} />
          </ProtectedRoute>
        }
      />

      {/* ── 404 Catch-all ── */}
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
};

export default AppRouter;

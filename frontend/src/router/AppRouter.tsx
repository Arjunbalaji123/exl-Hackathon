import React from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { authService } from '../services/api';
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
  children: React.ReactNode;
}

const ProtectedRoute: React.FC<ProtectedRouteProps> = ({ allowedRole, children }) => {
  const user = authService.getCurrentUser();

  if (!user) {
    // Not authenticated → redirect to login, preserve intended destination
    return <Navigate to="/login" replace />;
  }

  if (user.user_type !== allowedRole) {
    // Wrong role → send to their own dashboard
    return <Navigate to={`/dashboard/${user.user_type}`} replace />;
  }

  return <>{children}</>;
};

// ─────────────────────────────────────────────────────────────────────────────
// AppRouter
// Central route table. Import once into App.tsx.
// ─────────────────────────────────────────────────────────────────────────────
interface AppRouterProps {
  /** Called when a user successfully logs in, so App can update its user state. */
  onLoginSuccess: () => void;
}

export const AppRouter: React.FC<AppRouterProps> = ({ onLoginSuccess }) => {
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
          <ProtectedRoute allowedRole="patient">
            <PatientDashboard currentUser={authService.getCurrentUser()!} />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/hospital"
        element={
          <ProtectedRoute allowedRole="hospital">
            <HospitalDashboard currentUser={authService.getCurrentUser()!} />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/insurer"
        element={
          <ProtectedRoute allowedRole="insurer">
            <InsurerDashboard currentUser={authService.getCurrentUser()!} />
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard/admin"
        element={
          <ProtectedRoute allowedRole="admin">
            <AdminDashboard currentUser={authService.getCurrentUser()!} />
          </ProtectedRoute>
        }
      />

      {/* ── 404 Catch-all ── */}
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
};

export default AppRouter;

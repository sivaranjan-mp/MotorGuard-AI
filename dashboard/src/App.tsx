import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider } from "./auth/AuthContext";
import { AppShell } from "./components/AppShell";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { EventsPage } from "./pages/EventsPage";
import { HistoryPage } from "./pages/HistoryPage";
import { LoginPage } from "./pages/LoginPage";
import { MotorLivePage } from "./pages/MotorLivePage";
import { MotorsOverviewPage } from "./pages/MotorsOverviewPage";
import { ProfilesPage } from "./pages/ProfilesPage";
import { ReportsPage } from "./pages/ReportsPage";
import { UsersAdminPage } from "./pages/UsersAdminPage";
import "./styles6b.css";

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<ProtectedRoute />}>
        <Route element={<AppShell />}>
          <Route path="/motors" element={<MotorsOverviewPage />} />
          <Route path="/motors/:deviceId" element={<MotorLivePage />} />
          <Route path="/events" element={<EventsPage />} />
          <Route path="/history" element={<HistoryPage />} />
          <Route path="/profiles" element={<ProfilesPage />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route path="/users" element={<UsersAdminPage />} />
          <Route path="/" element={<Navigate to="/motors" replace />} />
          <Route path="*" element={<Navigate to="/motors" replace />} />
        </Route>
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;

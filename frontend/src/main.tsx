import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import { Spinner } from "./components/ui";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import Dashboard from "./pages/Dashboard";
import Deployments from "./pages/Deployments";
import Evaluation from "./pages/Evaluation";
import IncidentDetail from "./pages/IncidentDetail";
import Incidents from "./pages/Incidents";
import Knowledge from "./pages/Knowledge";
import Login from "./pages/Login";
import Logs from "./pages/Logs";
import Metrics from "./pages/Metrics";
import Services from "./pages/Services";
import SettingsPage from "./pages/Settings";
import Traces from "./pages/Traces";
import Workspace from "./pages/Workspace";

const qc = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } });

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <Spinner />;
  return user ? <>{children}</> : <Navigate to="/login" replace />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route element={<Protected><Layout /></Protected>}>
              <Route index element={<Dashboard />} />
              <Route path="incidents" element={<Incidents />} />
              <Route path="incidents/:id" element={<IncidentDetail />} />
              <Route path="workspace" element={<Workspace />} />
              <Route path="workspace/:incidentId" element={<Workspace />} />
              <Route path="logs" element={<Logs />} />
              <Route path="metrics" element={<Metrics />} />
              <Route path="deployments" element={<Deployments />} />
              <Route path="services" element={<Services />} />
              <Route path="knowledge" element={<Knowledge />} />
              <Route path="traces" element={<Traces />} />
              <Route path="traces/:id" element={<Traces />} />
              <Route path="evaluation" element={<Evaluation />} />
              <Route path="evaluation/:id" element={<Evaluation />} />
              <Route path="settings" element={<SettingsPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  </StrictMode>,
);

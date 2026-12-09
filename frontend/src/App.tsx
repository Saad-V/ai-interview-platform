import { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { InterviewProvider } from './contexts/InterviewContext';
import { AuthProvider } from './contexts/AuthContext';
import Navbar from './components/Navbar';
import PageTransition from './components/PageTransition';
import RequireAuth from './components/RequireAuth';
import LandingPage from './pages/LandingPage';
import AuthPage from './pages/AuthPage';
import SetupPage from './pages/SetupPage';
import PreparingPage from './pages/PreparingPage';
import InterviewPage from './pages/InterviewPage';
import ReportPage from './pages/ReportPage';
import SessionHistoryPage from './pages/SessionHistoryPage';
import SessionDetailPage from './pages/SessionDetailPage';
import WorkspaceLayout, { WorkspaceIndex } from './pages/workspaces/WorkspaceLayout';

const SampleReportPage = lazy(() => import('./pages/SampleReportPage'));
const PlatformPage = lazy(() => import('./pages/workspaces/PlatformPage'));
const OrganizationPage = lazy(() => import('./pages/workspaces/OrganizationPage'));
const StudentPage = lazy(() => import('./pages/workspaces/StudentPage'));
const CampaignsPage = lazy(() => import('./pages/workspaces/CampaignsPage'));
const ImportsPage = lazy(() => import('./pages/workspaces/ImportsPage'));
const BillingPage = lazy(() => import('./pages/workspaces/BillingPage'));
const PlatformBillingPage = lazy(() => import('./pages/workspaces/PlatformBillingPage'));
const InvitationPage = lazy(() => import('./pages/InvitationPage'));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <InterviewProvider>
        <BrowserRouter>
          <AuthProvider>
            <Navbar />
            <PageTransition>{(location) => (
              <Routes location={location}>
                <Route path="/" element={<LandingPage />} />
                <Route
                  path="/sample-report"
                  element={(
                    <Suspense fallback={<p className="px-5 pt-32 text-center text-sm text-text-secondary" role="status">Loading sample report…</p>}>
                      <SampleReportPage />
                    </Suspense>
                  )}
                />
                <Route path="/login" element={<AuthPage mode="login" />} />
                <Route path="/register" element={<AuthPage mode="register" />} />
                <Route path="/invite" element={<Suspense fallback={<p className="px-5 pt-28" role="status">Loading invitation…</p>}><InvitationPage /></Suspense>} />
                <Route element={<RequireAuth />}>
                  <Route element={<Suspense fallback={<p className="px-5 pt-28" role="status">Loading workspace…</p>}><WorkspaceLayout /></Suspense>}>
                    <Route path="/workspaces" element={<WorkspaceIndex />} />
                    <Route path="/platform" element={<PlatformPage />} />
                    <Route path="/platform/billing" element={<PlatformBillingPage />} />
                    <Route path="/organization/:slug" element={<OrganizationPage />} />
                    <Route path="/organization/:slug/campaigns" element={<CampaignsPage />} />
                    <Route path="/organization/:slug/imports" element={<ImportsPage />} />
                    <Route path="/organization/:slug/billing" element={<BillingPage />} />
                    <Route path="/student/:slug?" element={<StudentPage />} />
                  </Route>
                  <Route path="/setup" element={<SetupPage />} />
                  <Route path="/preparing" element={<PreparingPage />} />
                  <Route path="/preparing/:sessionId" element={<PreparingPage />} />
                  <Route path="/interview" element={<InterviewPage />} />
                  <Route path="/interview/:sessionId" element={<InterviewPage />} />
                  <Route path="/report" element={<ReportPage />} />
                  <Route path="/sessions" element={<SessionHistoryPage />} />
                  <Route path="/sessions/:sessionId" element={<SessionDetailPage />} />
                </Route>
              </Routes>
            )}</PageTransition>
          </AuthProvider>
        </BrowserRouter>
      </InterviewProvider>
    </QueryClientProvider>
  );
}

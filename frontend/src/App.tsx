import { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, useLocation, type Location } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MotionConfig } from 'framer-motion';
import { InterviewProvider } from './contexts/InterviewContext';
import { AuthProvider } from './contexts/AuthContext';
import Navbar from './components/Navbar';
import './pages/swiss-pages.css';
import PageTransition from './components/PageTransition';
import RequireAuth from './components/RequireAuth';
import LandingPage from './pages/LandingPage';
import AuthPage from './pages/AuthPage';
import AcceptInvitationPage from './pages/AcceptInvitationPage';
import SetupPage from './pages/SetupPage';
import PreparingPage from './pages/PreparingPage';
import InterviewCompletePage from './pages/InterviewCompletePage';
import ReportPage from './pages/ReportPage';
import SessionHistoryPage from './pages/SessionHistoryPage';
import SessionDetailPage from './pages/SessionDetailPage';
import WorkspaceLayout, { WorkspaceIndex } from './pages/workspaces/WorkspaceLayout';
import { usesWorkspaceSidebar } from './services/workspace';

const SampleReportPage = lazy(() => import('./pages/SampleReportPage'));
const InterviewPage = lazy(() => import('./pages/InterviewPage'));
const PlatformPage = lazy(() => import('./pages/workspaces/PlatformPage'));
const PlatformStatusPage = lazy(() => import('./pages/workspaces/PlatformStatusPage'));
const AccountsPage = lazy(() => import('./pages/workspaces/AccountsPage'));
const PlatformStudentsPage = lazy(() => import('./pages/workspaces/PlatformStudentsPage'));
const OrganizationPage = lazy(() => import('./pages/workspaces/OrganizationPage'));
const StudentRecordPage = lazy(() => import('./pages/workspaces/StudentRecordPage'));
const StudentPage = lazy(() => import('./pages/workspaces/StudentPage'));
const CampaignsPage = lazy(() => import('./pages/workspaces/CampaignsPage'));
const RoundsPage = lazy(() => import('./pages/workspaces/RoundsPage'));
const ImportsPage = lazy(() => import('./pages/workspaces/ImportsPage'));
const CohortsPage = lazy(() => import('./pages/workspaces/CohortsPage'));
const BillingPage = lazy(() => import('./pages/workspaces/BillingPage'));
const PlatformBillingPage = lazy(() => import('./pages/workspaces/PlatformBillingPage'));
const PlatformPlansPage = lazy(() => import('./pages/workspaces/PlatformPlansPage'));
const WorkspaceDirectory = lazy(() => import('./pages/workspaces/WorkspaceDirectory'));
const InvitationPage = lazy(() => import('./pages/InvitationPage'));
const RoundInvitationPage = lazy(() => import('./pages/RoundInvitationPage'));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

function AppRoutes({ location }: { location: Location }) {
  return (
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
      <Route path="/accept-invitation" element={<AcceptInvitationPage />} />
      <Route path="/invite" element={<Suspense fallback={<p className="px-5 pt-28" role="status">Loading invitation…</p>}><InvitationPage /></Suspense>} />
      <Route path="/round-invite" element={<Suspense fallback={<p className="px-5 pt-28" role="status">Loading invitation…</p>}><RoundInvitationPage /></Suspense>} />
      <Route element={<RequireAuth />}>
        <Route element={<WorkspaceLayout />}>
          <Route path="/workspaces" element={<WorkspaceIndex />} />
          <Route path="/workspaces/switch" element={<WorkspaceDirectory />} />
          <Route path="/platform" element={<PlatformPage />} />
          <Route path="/platform/overview" element={<PlatformStatusPage />} />
          <Route path="/platform/operations" element={<PlatformStatusPage operations />} />
          <Route path="/platform/accounts" element={<AccountsPage />} />
          <Route path="/platform/students" element={<PlatformStudentsPage />} />
          <Route path="/platform/billing" element={<PlatformBillingPage />} />
          <Route path="/platform/plans" element={<PlatformPlansPage />} />
          <Route path="/platform/usage" element={<PlatformBillingPage usageOnly />} />
          <Route path="/organization/:slug" element={<OrganizationPage />} />
          <Route path="/organization/:slug/students" element={<OrganizationPage section="students" />} />
          <Route path="/organization/:slug/team" element={<OrganizationPage section="team" />} />
          <Route path="/organization/:slug/settings" element={<OrganizationPage section="settings" />} />
          <Route path="/organization/:slug/reports" element={<OrganizationPage section="reports" />} />
          <Route path="/organization/:slug/students/:studentId" element={<StudentRecordPage />} />
          <Route path="/organization/:slug/campaigns" element={<CampaignsPage />} />
          <Route path="/organization/:slug/campaigns/:campaignId" element={<CampaignsPage />} />
          <Route path="/organization/:slug/campaigns/:campaignId/rounds" element={<RoundsPage />} />
          <Route path="/organization/:slug/imports" element={<ImportsPage />} />
          <Route path="/organization/:slug/cohorts" element={<CohortsPage />} />
          <Route path="/organization/:slug/billing" element={<BillingPage />} />
          <Route path="/student/:slug?" element={<StudentPage />} />
          <Route path="/student/:slug?/upcoming" element={<StudentPage section="upcoming" />} />
          <Route path="/student/:slug?/reports" element={<StudentPage section="reports" />} />
          <Route path="/student/:slug?/history" element={<StudentPage section="history" />} />
          <Route path="/student/:slug?/profile" element={<StudentPage section="profile" />} />
          <Route path="/sessions" element={<SessionHistoryPage />} />
          <Route path="/sessions/:sessionId" element={<SessionDetailPage />} />
        </Route>
        <Route path="/setup" element={<SetupPage />} />
        <Route path="/preparing" element={<PreparingPage />} />
        <Route path="/preparing/:sessionId" element={<PreparingPage />} />
        <Route path="/interview/:sessionId?" element={<Suspense fallback={
          <p className="grid min-h-dvh place-items-center text-text-secondary" role="status">Opening interview…</p>
        }><InterviewPage /></Suspense>} />
        <Route path="/interview/:sessionId/complete" element={<InterviewCompletePage />} />
        <Route path="/report" element={<ReportPage />} />
      </Route>
    </Routes>
  );
}

function AppPages() {
  const location = useLocation();
  const interview = /^\/interview(?:\/[^/]+)?\/?$/i.test(location.pathname);
  return <>
    <Navbar hidden={interview} />
    {interview || usesWorkspaceSidebar(location.pathname)
      ? <AppRoutes location={location} />
      : <PageTransition>{(frameLocation) => <AppRoutes location={frameLocation} />}</PageTransition>}
  </>;
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <InterviewProvider>
        <BrowserRouter>
          <AuthProvider>
            <MotionConfig reducedMotion="user">
              <AppPages />
            </MotionConfig>
          </AuthProvider>
        </BrowserRouter>
      </InterviewProvider>
    </QueryClientProvider>
  );
}

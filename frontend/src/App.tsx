import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { AppShell } from './components/AppShell'
import { LoadingBlock } from './components/Feedback'

const OverviewPage = lazy(() => import('./pages/OverviewPage').then((module) => ({ default: module.OverviewPage })))
const CampaignsPage = lazy(() => import('./pages/CampaignsPage').then((module) => ({ default: module.CampaignsPage })))
const CandidatesPage = lazy(() => import('./pages/CandidatesPage').then((module) => ({ default: module.CandidatesPage })))
const ApprovalsPage = lazy(() => import('./pages/ApprovalsPage').then((module) => ({ default: module.ApprovalsPage })))
const IntegrationsPage = lazy(() => import('./pages/IntegrationsPage').then((module) => ({ default: module.IntegrationsPage })))
const AgentPage = lazy(() => import('./pages/AgentPage').then((module) => ({ default: module.AgentPage })))

export default function App() {
  return <Suspense fallback={<LoadingBlock label="Ekran hazırlanıyor…" />}><Routes>
      <Route element={<AppShell />}>
        <Route index element={<OverviewPage />} />
        <Route path="kampanyalar" element={<CampaignsPage />} />
        <Route path="agent" element={<AgentPage />} />
        <Route path="adaylar" element={<CandidatesPage />} />
        <Route path="onaylar" element={<ApprovalsPage />} />
        <Route path="entegrasyonlar" element={<IntegrationsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes></Suspense>
}

import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, Route, Routes, useParams } from 'react-router'

import type { Me } from './api/client'
import { useEventStream } from './api/events'
import { useMe } from './api/queries'
import { Header, Page } from './components/Layout'
import { Button, ErrorNote, Loading } from './components/ui'
import { errorText } from './lib/format'
import { ConnectPage } from './pages/Connect'
import { DevicePage } from './pages/Device'
import { Home } from './pages/Home'
import { ForYouPage } from './pages/ForYou'
import { JoinPage } from './pages/Join'
import { LinkPage, OldLinkPage } from './pages/Link'
import { SettingsPage } from './pages/Settings'
import { TeamPage } from './pages/Team'
import { TeamSettingsPage } from './pages/TeamSettings'
import { BoardPage, BoardSettingsPage } from './pages/Board'
import { PlanPage, PlansPage } from './pages/Plans'
import { PromisesPage } from './pages/Promises'
import { TaskPage, TopicPage } from './pages/Topic'
import { ChoosePseudonym, Welcome } from './pages/Welcome'

function NotFound() {
  const { t } = useTranslation()
  return (
    <Page title={t('notFound.title')}>
      <Link to="/" className="text-amber-700 hover:underline dark:text-amber-400">
        {t('notFound.home')}
      </Link>
    </Page>
  )
}

/** An address from before slugs and per-Team numbers (decision 0025); it says so. */
function OldAddress() {
  const { t } = useTranslation()
  return (
    <Page title={t('oldAddress.title')}>
      <p className="mb-3 text-sm text-stone-600 dark:text-stone-400">{t('oldAddress.lead')}</p>
      <Link to="/" className="text-amber-700 hover:underline dark:text-amber-400">
        {t('notFound.home')}
      </Link>
    </Page>
  )
}

/** A file's page address opens the file itself, which the API serves (decision 0025). */
function FileAddress() {
  const { team = '', number = '' } = useParams()
  useEffect(() => {
    window.location.replace(`/api/team/${encodeURIComponent(team)}/file/${encodeURIComponent(number)}${window.location.search}`)
  }, [team, number])
  return <Page><Loading /></Page>
}

function Shell({ me }: { me: Me }) {
  useEventStream(true)
  return (
    <div className="flex min-h-dvh flex-col">
      <Header me={me} />
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/for-you" element={<ForYouPage />} />
        <Route path="/team/:team" element={<TeamPage />} />
        <Route path="/team/:team/area/:area" element={<TeamPage />} />
        <Route path="/team/:team/topic/:number" element={<TopicPage me={me} kind="free" />} />
        <Route path="/team/:team/task/:number" element={<TaskPage me={me} />} />
        <Route path="/team/:team/task/:number/data" element={<TaskPage me={me} tab="data" />} />
        <Route path="/team/:team/board" element={<BoardPage />} />
        <Route path="/team/:team/board/settings" element={<BoardSettingsPage />} />
        <Route path="/team/:team/settings" element={<TeamSettingsPage />} />
        <Route path="/team/:team/promises" element={<PromisesPage />} />
        <Route path="/team/:team/plans" element={<PlansPage />} />
        <Route path="/team/:team/plan/:number" element={<PlanPage />} />
        <Route path="/team/:team/file/:number" element={<FileAddress />} />
        <Route path="/inbox" element={<ForYouPage />} />
        <Route path="/teams/:id" element={<OldAddress />} />
        <Route path="/topics/:id" element={<OldAddress />} />
        <Route path="/device" element={<DevicePage />} />
        <Route path="/join/:token" element={<JoinPage />} />
        <Route path="/profile/settings" element={<SettingsPage me={me} />} />
        <Route path="/settings" element={<Navigate to="/profile/settings" replace />} />
        <Route path="/connect" element={<ConnectPage me={me} />} />
        <Route path="/link/:token" element={<LinkPage />} />
        <Route path="/assistants/:id/link" element={<OldLinkPage />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </div>
  )
}

/**
 * Who is here decides the screen: nobody — the welcome page with login, staying on
 * the same address so that login comes back to it; no name yet — only the name form;
 * otherwise the app.
 */
export default function App() {
  const { t } = useTranslation()
  const me = useMe()
  if (me.isPending) {
    return (
      <div className="mx-auto max-w-2xl px-4 pt-24">
        <Loading />
      </div>
    )
  }
  if (me.isError) {
    return (
      <div className="mx-auto flex max-w-2xl flex-col gap-3 px-4 pt-24">
        <ErrorNote>{errorText(me.error, t)}</ErrorNote>
        <div>
          <Button onClick={() => void me.refetch()}>{t('common.retry')}</Button>
        </div>
      </div>
    )
  }
  if (!me.data) return <Welcome />
  if (!me.data.pseudonym) return <ChoosePseudonym github={me.data.github ?? false} />
  return <Shell me={me.data} />
}

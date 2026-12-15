import { useEffect, useRef } from 'react'
import { AppShell } from './components/AppShell'
import { CapabilitiesProvider } from './hooks/CapabilitiesProvider'
import { FiltersProvider } from './hooks/FiltersProvider'
import { useHashRoute, hrefFor } from './hooks/useHashRoute'
import { AppliedPage } from './pages/AppliedPage'
import { CandidatesPage } from './pages/CandidatesPage'
import { DailyListPage } from './pages/DailyListPage'
import { ResumeReviewPage } from './pages/ResumeReviewPage'
import { DeckPage } from './pages/DeckPage'

function NotFound() {
  return (
    <div className="dk-empty">
      <h1>找不到這個頁面</h1>
      <p className="dk-muted">網址可能打錯了。</p>
      <a href={hrefFor({ name: 'deck' })}>回到今日職缺</a>
    </div>
  )
}

const TITLE: Record<string, string> = {
  deck: '今日職缺',
  list: '每日職缺清單',
  candidates: '候選清單',
  applied: '投遞紀錄',
  review: '核准履歷',
  job: '職缺',
  notfound: '找不到這個頁面',
}

export default function App() {
  const { route } = useHashRoute()

  // Each page has its own title, and moving to another page moves the focus to its content, so a
  // screen reader says where it is (not on the first load, which the browser announces itself).
  const first = useRef(true)
  useEffect(() => {
    document.title = `${TITLE[route.name] ?? '求職助理'} · 求職助理`
    if (first.current) {
      first.current = false
      return
    }
    document.getElementById('main')?.focus({ preventScroll: true })
  }, [route.name])

  return (
    <CapabilitiesProvider>
      <FiltersProvider>
        <AppShell route={route}>
          {route.name === 'deck' && <DeckPage />}
          {route.name === 'list' && <DailyListPage />}
          {route.name === 'candidates' && <CandidatesPage />}
          {route.name === 'applied' && <AppliedPage />}
          {route.name === 'review' && (
            <ResumeReviewPage key={`${route.id}-${route.resumeId}`} postingId={route.id} resumeId={route.resumeId} />
          )}
          {route.name === 'job' && <NotFound />}
          {route.name === 'notfound' && <NotFound />}
        </AppShell>
      </FiltersProvider>
    </CapabilitiesProvider>
  )
}

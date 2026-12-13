import { AppShell } from './components/AppShell'
import { CapabilitiesProvider } from './hooks/CapabilitiesProvider'
import { FiltersProvider } from './hooks/FiltersProvider'
import { useHashRoute, hrefFor } from './hooks/useHashRoute'
import { CandidatesPage } from './pages/CandidatesPage'
import { DailyListPage } from './pages/DailyListPage'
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

export default function App() {
  const { route } = useHashRoute()

  return (
    <CapabilitiesProvider>
      <FiltersProvider>
        <AppShell route={route}>
          {route.name === 'deck' && <DeckPage />}
          {route.name === 'list' && <DailyListPage />}
          {route.name === 'candidates' && <CandidatesPage />}
          {route.name === 'job' && <NotFound />}
          {route.name === 'notfound' && <NotFound />}
        </AppShell>
      </FiltersProvider>
    </CapabilitiesProvider>
  )
}

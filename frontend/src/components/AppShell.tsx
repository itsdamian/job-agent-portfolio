import type { ReactNode } from 'react'
import { hrefFor, type Route } from '../hooks/useHashRoute'
import { CapabilityBanner } from './CapabilityBanner'
import { CostPill } from './CostPill'
import { TokenPrompt } from './TokenPrompt'

const NAV: { label: string; route: Route; active: Route['name'][] }[] = [
  { label: '今日職缺', route: { name: 'deck' }, active: ['deck', 'list'] },
  { label: '候選', route: { name: 'candidates' }, active: ['candidates', 'job', 'review'] },
  { label: '投遞紀錄', route: { name: 'applied' }, active: ['applied'] },
]

/** The frame around every screen: the title bar, the navigation and the notices that apply everywhere. */
export function AppShell({ route, children }: { route: Route; children: ReactNode }) {
  return (
    <div className="dk-shell">
      <header className="dk-topbar">
        <span className="dk-brand">jobagent</span>
        <div className="dk-top-right">
          <CostPill />
        </div>
      </header>
      <nav className="dk-nav" aria-label="主要">
        {NAV.map((item) => (
          <a
            key={item.label}
            href={hrefFor(item.route)}
            aria-current={item.active.includes(route.name) ? 'page' : undefined}
          >
            {item.label}
          </a>
        ))}
      </nav>
      <main className="dk-main" id="main" tabIndex={-1}>
        <TokenPrompt />
        <CapabilityBanner />
        {children}
      </main>
    </div>
  )
}

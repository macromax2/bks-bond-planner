import { useEffect, useMemo, useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'

type Summary = {
  capital: number
  monthly_coupon_avg: number
  weighted_ytm: number | null
  nearest_payment: { date: string; amount: number; ticker: string; name?: string } | null
  issuers: { issuer: string; value: number; share: number; alert: boolean }[]
  structure: { ofz: number; corporate: number; fixed: number; floater: number }
}
type CalendarWeek = { week: string; week_start: string; amount: number; has_payment: boolean; items: { date: string; ticker: string; amount: number }[] }

const fmtRub = (v?: number | null) => v == null ? '—' : new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB', maximumFractionDigits: 0 }).format(v)
const fmtPct = (v?: number | null) => v == null ? '—' : `${v.toFixed(2)}%`

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const token = localStorage.getItem('token')
  const res = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers || {}),
    },
  })
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

function Card({ title, value, hint }: { title: string; value: string; hint?: string }) {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="text-sm text-slate-500 dark:text-slate-400">{title}</div>
      <div className="mt-2 text-2xl font-semibold text-slate-900 dark:text-white">{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-400">{hint}</div>}
    </div>
  )
}

function useSummary() {
  const [data, setData] = useState<Summary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const load = async () => {
    setLoading(true); setError(null)
    try { setData(await api<Summary>('/api/dashboard/summary')) }
    catch (e: any) { setError(e.message || 'Ошибка загрузки') }
    finally { setLoading(false) }
  }
  return { data, error, loading, load }
}

function Dashboard() {
  const { data, error, loading, load } = useSummary()
  useEffect(() => { if (localStorage.getItem('token')) load() }, [])
  const nearest = data?.nearest_payment
  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Дашборд</h1>
          <p className="text-sm text-slate-500">Минимум шума — только ключевые метрики по облигациям.</p>
        </div>
        <button onClick={load} className="rounded-xl bg-slate-900 px-4 py-2 text-sm text-white dark:bg-white dark:text-slate-900">Обновить</button>
      </div>
      {error && <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Card title="Капитал в облигациях" value={fmtRub(data?.capital)} hint="Позиции × текущая цена + НКД" />
        <Card title="Средний купон в месяц" value={fmtRub(data?.monthly_coupon_avg)} hint="Годовой купонный поток / 12" />
        <Card title="Средневзвешенная YTM" value={fmtPct(data?.weighted_ytm)} hint="% годовых" />
        <Card title="Ближайшая выплата" value={nearest ? fmtRub(nearest.amount) : '—'} hint={nearest ? `${nearest.date} · ${nearest.ticker}` : 'Нет данных'} />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-4 font-medium">Эмитенты</h2>
          <div className="space-y-3">
            {(data?.issuers || []).map((i) => (
              <div key={i.issuer}>
                <div className="mb-1 flex justify-between text-sm">
                  <span className={i.alert ? 'text-amber-600 font-medium' : ''}>{i.issuer}</span>
                  <span className="text-slate-500">{fmtRub(i.value)} · {(i.share * 100).toFixed(1)}%</span>
                </div>
                <div className="h-2 rounded bg-slate-100 dark:bg-slate-800">
                  <div className={`h-2 rounded ${i.alert ? 'bg-amber-500' : 'bg-slate-800 dark:bg-slate-200'}`} style={{ width: `${Math.min(i.share * 100, 100)}%` }} />
                </div>
              </div>
            ))}
            {!data?.issuers?.length && <div className="text-sm text-slate-500">{loading ? 'Загрузка...' : 'Нет данных. Войдите в демо или синхронизируйте БКС.'}</div>}
          </div>
        </div>
        <div className="rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-4 font-medium">Структура</h2>
          <div className="space-y-4 text-sm">
            <Row label="ОФЗ" value={data?.structure.ofz} total={data?.capital} />
            <Row label="Корпоративные" value={data?.structure.corporate} total={data?.capital} />
            <Row label="Фиксированный купон" value={data?.structure.fixed} total={data?.capital} />
            <Row label="Флоатеры" value={data?.structure.floater} total={data?.capital} />
          </div>
        </div>
      </div>
    </div>
  )
}

function Row({ label, value, total }: { label: string; value?: number; total?: number }) {
  const share = total ? ((value || 0) / total) * 100 : 0
  return (
    <div>
      <div className="mb-1 flex justify-between"><span>{label}</span><span className="text-slate-500">{fmtRub(value)} · {share.toFixed(1)}%</span></div>
      <div className="h-2 rounded bg-slate-100 dark:bg-slate-800"><div className="h-2 rounded bg-sky-600" style={{ width: `${Math.min(share, 100)}%` }} /></div>
    </div>
  )
}

function CalendarPage() {
  const [weeks, setWeeks] = useState<CalendarWeek[]>([])
  const [error, setError] = useState<string | null>(null)
  const load = async () => {
    setError(null)
    try { const r = await api<{ weeks: CalendarWeek[] }>('/api/dashboard/calendar?weeks=52'); setWeeks(r.weeks) }
    catch (e: any) { setError(e.message || 'Ошибка') }
  }
  useEffect(() => { if (localStorage.getItem('token')) load() }, [])
  return (
    <div className="space-y-6">
      <div className="flex items-end justify-between">
        <div><h1 className="text-2xl font-semibold">Купонный календарь</h1><p className="text-sm text-slate-500">52 недели. Зеленая — есть выплата, серая — пробел.</p></div>
        <button onClick={load} className="rounded-xl bg-slate-900 px-4 py-2 text-sm text-white dark:bg-white dark:text-slate-900">Обновить</button>
      </div>
      {error && <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div>}
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-6">
        {weeks.map((w) => (
          <div key={w.week} className={`rounded-xl border p-3 text-sm ${w.has_payment ? 'border-emerald-200 bg-emerald-50 dark:border-emerald-900 dark:bg-emerald-950/30' : 'border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-900'}`}>
            <div className="text-xs text-slate-500">{w.week_start}</div>
            <div className="mt-1 font-medium">{fmtRub(w.amount)}</div>
            <div className="mt-1 text-xs text-slate-500">{w.items.map(i => i.ticker).slice(0,2).join(', ')}{w.items.length > 2 ? '…' : ''}</div>
          </div>
        ))}
      </div>
      {!weeks.length && <div className="text-sm text-slate-500">Нет данных. Войдите в демо.</div>}
    </div>
  )
}

function SettingsPage({ onAuth }: { onAuth: () => void }) {
  const [status, setStatus] = useState<string>('')
  const demoLogin = async () => {
    setStatus('Входим в демо...')
    try {
      const r = await api<{ access_token: string }>('/api/demo/login', { method: 'POST' })
      localStorage.setItem('token', r.access_token)
      setStatus('Демо-режим активирован. Данные загружены.')
      onAuth()
    } catch (e: any) { setStatus(`Ошибка: ${e.message}`) }
  }
  const logout = () => { localStorage.removeItem('token'); setStatus('Токен удалён.'); onAuth() }
  return (
    <div className="space-y-6">
      <div><h1 className="text-2xl font-semibold">Настройки</h1><p className="text-sm text-slate-500">Подключение БКС, демо-режим, параметры стратегий.</p></div>
      <div className="rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900 space-y-4">
        <h2 className="font-medium">Демо-режим</h2>
        <p className="text-sm text-slate-500">Создаёт демо-пользователя и наполняет портфель тестовыми облигациями/купонами для проверки дашборда и календаря.</p>
        <div className="flex gap-3">
          <button onClick={demoLogin} className="rounded-xl bg-slate-900 px-4 py-2 text-sm text-white dark:bg-white dark:text-slate-900">Войти в демо</button>
          <button onClick={logout} className="rounded-xl border border-slate-300 px-4 py-2 text-sm dark:border-slate-700">Выйти</button>
        </div>
        {status && <div className="text-sm text-slate-600 dark:text-slate-300">{status}</div>}
      </div>
      <div className="rounded-2xl border border-dashed border-slate-300 p-6 text-sm text-slate-500 dark:border-slate-700">
        Боевое подключение БКС: будет через форму ввода read-only refresh-token (endpoint `/api/bks/connect` уже есть в backend).
      </div>
    </div>
  )
}

function Placeholder({ title, text }: { title: string; text: string }) {
  return <div className="space-y-3"><h1 className="text-2xl font-semibold">{title}</h1><div className="rounded-2xl border border-dashed border-slate-300 p-6 text-sm text-slate-500 dark:border-slate-700">{text}</div></div>
}

const nav = [
  { to: '/', label: 'Дашборд' },
  { to: '/calendar', label: 'Календарь' },
  { to: '/advisor', label: 'Советник' },
  { to: '/settings', label: 'Настройки' },
]

export default function App() {
  const [authed, setAuthed] = useState(!!localStorage.getItem('token'))
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <div className="mx-auto flex max-w-7xl gap-6 px-4 py-6">
        <aside className="w-56 shrink-0">
          <div className="mb-6 px-3">
            <div className="text-lg font-semibold">BKS Bond Planner</div>
            <div className="text-xs text-slate-500">{authed ? 'Демо/сессия активна' : 'Не авторизован'}</div>
          </div>
          <nav className="space-y-1">
            {nav.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.to === '/'} className={({ isActive }) => `block rounded-xl px-3 py-2 text-sm ${isActive ? 'bg-slate-900 text-white dark:bg-white dark:text-slate-900' : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-900'}`}>
                {item.label}
              </NavLink>
            ))}
          </nav>
        </aside>
        <main className="min-w-0 flex-1">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/calendar" element={<CalendarPage />} />
            <Route path="/advisor" element={<Placeholder title="Умный советник" text="Стратегии: купоны каждую неделю, лесенка, баланс ОФЗ/флоатеры, цель по купонному доходу. Следующий шаг — реализовать движок рекомендаций на данных портфеля и MOEX." />} />
            <Route path="/settings" element={<SettingsPage onAuth={() => setAuthed(!!localStorage.getItem('token'))} />} />
          </Routes>
        </main>
      </div>
    </div>
  )
}

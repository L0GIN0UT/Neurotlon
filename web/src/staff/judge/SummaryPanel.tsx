import type { StaffApi } from '../api.ts'
import { ExportLink } from '../ExportLink.tsx'
import { useLoader } from '../hooks.ts'
import { ErrorText } from '../ui.tsx'
import { lacksComponents, setsOffRules } from '../resultPatch.ts'
import { LockPanel } from './LockPanel.tsx'
import { TeamScore } from './TeamScore.tsx'
import { UnlockPanel } from './UnlockPanel.tsx'
import './Summary.css'

export type SummaryTarget = 'conflicts' | 'corrections' | 'search'

interface Props {
  api: StaffApi
  onNavigate: (tab: SummaryTarget) => void
}

interface Totals {
  total: number
  confirmed: number
  locked: number
  conflicts: number
  openCorrections: number
  /** Футбольные результаты без разбивки: в командное K не входят. */
  legacyFootball: number
  /** Результаты понга, принятые со счётом не по настройкам. */
  offRules: number
  /** Победы в понге, ждущие технической победы. */
  awaiting: number
}

async function loadTotals(api: StaffApi): Promise<Totals> {
  const [results, conflicts, corrections] = await Promise.all([
    api.allResults(),
    api.conflicts(),
    api.corrections('open'),
  ])
  const active = results.filter((r) => !r.voided)
  return {
    total: active.length,
    confirmed: active.filter((r) => r.status === 'confirmed').length,
    locked: active.filter((r) => r.status === 'locked').length,
    conflicts: conflicts.length,
    openCorrections: corrections.length,
    legacyFootball: active.filter(lacksComponents).length,
    offRules: active.filter(setsOffRules).length,
    awaiting: active.filter((r) => r.awaiting_technical_win).length,
  }
}

/** Невыполненные пункты чек-листа: показываются и в окне подтверждения фиксации. */
function unreadyItems(t: Totals): string[] {
  const items: string[] = []
  if (t.conflicts > 0) items.push(`Неразрешённых конфликтов: ${t.conflicts}`)
  if (t.openCorrections > 0) items.push(`Открытых запросов на исправление: ${t.openCorrections}`)
  if (t.legacyFootball > 0) {
    items.push(`Футбольных результатов без разбивки (не входят в K): ${t.legacyFootball}`)
  }
  if (t.awaiting > 0) items.push(`Победы в понге ждут технической победы: ${t.awaiting}`)
  if (t.confirmed === 0) items.push('Нет подтверждённых результатов для фиксации')
  return items
}

function CheckIcon({ ok }: { ok: boolean }) {
  return (
    <svg
      className="mark"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      role="img"
      aria-label={ok ? 'Выполнено' : 'Требует внимания'}
    >
      {ok ? (
        <>
          <circle cx="12" cy="12" r="9" />
          <path d="m8 12.5 3 3 5-6" />
        </>
      ) : (
        <>
          <path d="M12 3 2.5 20h19L12 3Z" />
          <path d="M12 10v4M12 17.2v.01" />
        </>
      )}
    </svg>
  )
}

interface CheckProps {
  ok: boolean
  text: string
  link?: { label: string; onClick: () => void }
}

function CheckItem({ ok, text, link }: CheckProps) {
  return (
    <li className={ok ? 'ok' : 'attention'}>
      <CheckIcon ok={ok} />
      <span className="text">{text}</span>
      {!ok && link && (
        <button type="button" className="link" onClick={link.onClick}>
          {link.label}
        </button>
      )}
    </li>
  )
}

interface TileProps {
  label: string
  value: number | undefined
  tone?: 'good' | 'warn' | 'bad'
}

function Tile({ label, value, tone }: TileProps) {
  return (
    <div className={`summary-tile ${tone ?? ''}`}>
      <dt>{label}</dt>
      <dd>
        {value ?? (
          <>
            <span aria-hidden="true">…</span>
            <span className="sr">загрузка</span>
          </>
        )}
      </dd>
    </div>
  )
}

export function SummaryPanel({ api, onNavigate }: Props) {
  const loader = useLoader(() => loadTotals(api))
  const totals = loader.data
  const standings = useLoader(() => api.standings())
  // после фиксации и её снятия заново нужны и счётчики, и расчёт
  const reload = () => {
    loader.reload()
    standings.reload()
  }

  return (
    <>
      <ErrorText error={loader.error} />
      {loader.error !== null && <p className="hint">Данные могли устареть</p>}
      <dl className="summary-tiles" aria-label="Сводка" aria-busy={totals === undefined}>
        <Tile label="Всего результатов" value={totals?.total} />
        <Tile label="Подтверждено" value={totals?.confirmed} tone="good" />
        <Tile label="Зафиксировано" value={totals?.locked} />
        <Tile
          label="Конфликтов"
          value={totals?.conflicts}
          tone={totals && totals.conflicts > 0 ? 'bad' : undefined}
        />
        <Tile
          label="Открытых запросов на исправление"
          value={totals?.openCorrections}
          tone={totals && totals.openCorrections > 0 ? 'warn' : undefined}
        />
      </dl>

      <TeamScore board={standings} />

      {totals !== undefined && totals.locked > 0 && (
        <UnlockPanel api={api} onUnlocked={reload} />
      )}

      <section className="card stack">
        <h2>Готовность к фиксации</h2>
        {totals ? (
          <ul className="summary-check">
            <CheckItem
              ok={totals.conflicts === 0}
              text={
                totals.conflicts === 0
                  ? 'Нет конфликтов результатов'
                  : `Есть конфликты результатов: ${totals.conflicts}`
              }
              link={{ label: 'Перейти к конфликтам', onClick: () => onNavigate('conflicts') }}
            />
            <CheckItem
              ok={totals.openCorrections === 0}
              text={
                totals.openCorrections === 0
                  ? 'Нет открытых запросов на исправление'
                  : `Есть открытые запросы на исправление: ${totals.openCorrections}`
              }
              link={{ label: 'Перейти к запросам', onClick: () => onNavigate('corrections') }}
            />
            <CheckItem
              ok={totals.legacyFootball === 0}
              text={
                totals.legacyFootball === 0
                  ? 'У всех футбольных результатов есть разбивка на змейку и ворота'
                  : `Футбольные результаты без разбивки, не входят в K: ${totals.legacyFootball}`
              }
              link={{ label: 'Перейти к правке', onClick: () => onNavigate('search') }}
            />
            {totals.awaiting > 0 && (
              <CheckItem
                ok={false}
                text={`Ждут технической победы (не засчитаны): ${totals.awaiting}`}
                link={{ label: 'Перейти к победам', onClick: () => onNavigate('search') }}
              />
            )}
            {totals.offRules > 0 && (
              <CheckItem
                ok={false}
                text={`Результаты понга, принятые со счётом не по настройкам: ${totals.offRules}`}
                link={{ label: 'Проверить в поиске', onClick: () => onNavigate('search') }}
              />
            )}
            <CheckItem
              ok={totals.confirmed > 0}
              text={`Есть что фиксировать (подтверждённых результатов: ${totals.confirmed})`}
            />
          </ul>
        ) : (
          <p className="hint">{loader.error ? 'Не удалось проверить готовность.' : 'Проверяем…'}</p>
        )}
        <p className="hint">
          Зафиксировать можно и при невыполненных пунктах: решение за админом, перед фиксацией
          будет предупреждение.
        </p>
      </section>

      <div className="summary-actions">
        <LockPanel
          api={api}
          warnings={
            totals && loader.error === null ? unreadyItems(totals) : ['Не удалось проверить готовность']
          }
          onLocked={reload}
          onOpen={reload}
        />
        <ExportLink />
      </div>
    </>
  )
}

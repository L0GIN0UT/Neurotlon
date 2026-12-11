// Голова сверху (нос вверху, уши по бокам, чёрный обод повязки) с шестью электродами: так же
// её показывает NeuroPlayPro. Крупная перед калибровкой и компактная в настройке стенда.
import { contactLine, ELECTRODE_ORDER, PLACES, qualityOf } from './electrodes.ts'
import * as t from './texts.ts'
import type { ElectrodeName, ElectrodeQuality, ElectrodeView } from './types.ts'

/** Значок состояния: читается и без цвета. */
const MARKS: Record<ElectrodeQuality, string> = {
  good: 'M -5 0 L -1.5 4 L 5.5 -4',
  unstable: 'M 0 -5.5 L 0 1.5 M 0 5 L 0 5.3',
  bad: 'M -4 -4 L 4 4 M 4 -4 L -4 4',
  none: 'M -4.5 0 L 4.5 0',
}

function Electrode({ name, quality }: { name: ElectrodeName; quality: ElectrodeQuality }) {
  const [x, y] = PLACES[name]
  return (
    <g
      className={`electrode electrode-${quality}`}
      data-testid={`electrode-${name}`}
      data-quality={quality}
      transform={`translate(${x} ${y})`}
    >
      <title>{`${name}: ${t.CONTACT.quality[quality]}`}</title>
      <circle className="electrode-dot" r="18" />
      <text textAnchor="middle" dominantBaseline="central">
        {name}
      </text>
      <circle className="electrode-badge" cx="13" cy="-13" r="9" />
      <path d={MARKS[quality]} transform="translate(13 -13)" />
    </g>
  )
}

function summaryOf(electrodes: readonly ElectrodeView[]): string {
  const states = ELECTRODE_ORDER.map((name) => `${name}: ${t.CONTACT.quality[qualityOf(electrodes, name)]}`).join(', ')
  return `${t.CONTACT.title}. ${states}`
}

/** Схема и одна короткая строка: что поправить. */
export function ContactMap({
  electrodes,
  compact = false,
}: {
  electrodes: readonly ElectrodeView[]
  compact?: boolean
}) {
  return (
    <div className={compact ? 'contact contact-compact' : 'contact'} data-testid="contact-map">
      <svg className="contact-head" viewBox="-122 -120 244 224" role="img" aria-label={summaryOf(electrodes)}>
        <path className="head-skin" d="M -19 -97 L 0 -118 L 19 -97 Z" />
        <ellipse className="head-skin" cx="-100" cy="0" rx="18" ry="24" />
        <ellipse className="head-skin" cx="100" cy="0" rx="18" ry="24" />
        <circle className="head-band" r="100" />
        <circle className="head-skin" r="80" />
        {ELECTRODE_ORDER.map((name) => (
          <Electrode key={name} name={name} quality={qualityOf(electrodes, name)} />
        ))}
      </svg>
      <p className="contact-line" data-testid="contact-hint" aria-live="polite">
        {contactLine(electrodes)}
      </p>
    </div>
  )
}

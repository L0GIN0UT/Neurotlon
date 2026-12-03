// Схема головы сверху (нос вверху, уши по бокам) с электродами повязки и подсказкой под ней.
import { contactHints, ELECTRODE_ORDER, qualityOf } from './electrodes.ts'
import * as t from './texts.ts'
import type { ElectrodeName, ElectrodeQuality, ElectrodeView } from './types.ts'

interface Place {
  x: number
  y: number
  labelX: number
  labelY: number
  anchor: 'start' | 'middle' | 'end'
}

const PLACES: Record<ElectrodeName, Place> = {
  T3: { x: 178, y: 188, labelX: 122, labelY: 182, anchor: 'end' },
  T4: { x: 382, y: 188, labelX: 438, labelY: 182, anchor: 'start' },
  O1: { x: 227, y: 277, labelX: 170, labelY: 340, anchor: 'middle' },
  O2: { x: 333, y: 277, labelX: 390, labelY: 340, anchor: 'middle' },
}

/** Значок внутри кружка: состояние читается и без цвета. */
const MARKS: Record<ElectrodeQuality, string> = {
  good: 'M -10 1 L -3 8 L 11 -7',
  unstable: 'M 0 -11 L 0 3 M 0 10 L 0 10.5',
  bad: 'M -8 -8 L 8 8 M 8 -8 L -8 8',
  none: 'M -9 0 L 9 0',
}

function Electrode({ name, quality }: { name: ElectrodeName; quality: ElectrodeQuality }) {
  const place = PLACES[name]
  return (
    <g className={`electrode electrode-${quality}`} data-testid={`electrode-${name}`} data-quality={quality}>
      <circle cx={place.x} cy={place.y} r="22" />
      <path d={MARKS[quality]} transform={`translate(${place.x} ${place.y})`} />
      <text x={place.labelX} y={place.labelY} textAnchor={place.anchor}>
        <tspan className="electrode-name">{t.CONTACT.names[name]}</tspan>
        <tspan className="electrode-state" x={place.labelX} dy="25">
          {t.CONTACT.quality[quality]}
        </tspan>
      </text>
    </g>
  )
}

export function ContactMap({ electrodes }: { electrodes: readonly ElectrodeView[] }) {
  const summary = ELECTRODE_ORDER.map((name) => `${name}: ${t.CONTACT.quality[qualityOf(electrodes, name)]}`).join(', ')
  return (
    <div className="contact" data-testid="contact-map">
      <p className="contact-title">{t.CONTACT.title}</p>
      <svg className="contact-head" viewBox="-24 8 608 384" role="img" aria-label={`${t.CONTACT.title}. ${summary}`}>
        <path className="head-line" d="M 256 52 L 280 18 L 304 52" />
        <path className="head-line" d="M 146 160 C 120 152 120 224 146 216" />
        <path className="head-line" d="M 414 160 C 440 152 440 224 414 216" />
        <circle className="head-shape" cx="280" cy="185" r="137" />
        <g className="electrode electrode-none electrode-forehead" data-testid="electrode-forehead" data-quality="none">
          <circle cx="252" cy="88" r="13" />
          <circle cx="308" cy="88" r="13" />
          <text x="280" y="125" textAnchor="middle">
            <tspan>{t.CONTACT.forehead}</tspan>
            <tspan x="280" dy="20">
              {t.CONTACT.notRated}
            </tspan>
          </text>
        </g>
        {ELECTRODE_ORDER.map((name) => (
          <Electrode key={name} name={name} quality={qualityOf(electrodes, name)} />
        ))}
      </svg>
      <div className="contact-hint" data-testid="contact-hint" aria-live="polite">
        {contactHints(electrodes).map((line) => (
          <p key={line}>{line}</p>
        ))}
      </div>
    </div>
  )
}

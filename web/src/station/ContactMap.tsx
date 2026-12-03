// Схема головы сверху (нос вверху, уши по бокам) с электродами повязки и подсказкой: полная перед
// калибровкой и компактная в настройке стенда.
import { contactHints, contactLine, ELECTRODE_ORDER, qualityOf } from './electrodes.ts'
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

/** Компактная схема: только имя электрода, подписи ближе и крупнее. */
const COMPACT_LABELS: Record<ElectrodeName, Pick<Place, 'labelX' | 'labelY' | 'anchor'>> = {
  T3: { labelX: 128, labelY: 199, anchor: 'end' },
  T4: { labelX: 432, labelY: 199, anchor: 'start' },
  O1: { labelX: 205, labelY: 357, anchor: 'middle' },
  O2: { labelX: 355, labelY: 357, anchor: 'middle' },
}

function HeadOutline() {
  return (
    <>
      <path className="head-line" d="M 256 52 L 280 18 L 304 52" />
      <path className="head-line" d="M 146 160 C 120 152 120 224 146 216" />
      <path className="head-line" d="M 414 160 C 440 152 440 224 414 216" />
      <circle className="head-shape" cx="280" cy="185" r="137" />
    </>
  )
}

function Dot({ name, quality, radius }: { name: ElectrodeName; quality: ElectrodeQuality; radius: number }) {
  const place = PLACES[name]
  return (
    <>
      <circle cx={place.x} cy={place.y} r={radius} />
      <path d={MARKS[quality]} transform={`translate(${place.x} ${place.y}) scale(${radius / 22})`} />
    </>
  )
}

function CompactElectrode({ name, quality }: { name: ElectrodeName; quality: ElectrodeQuality }) {
  const label = COMPACT_LABELS[name]
  return (
    <g className={`electrode electrode-${quality}`} data-testid={`electrode-${name}`} data-quality={quality}>
      <title>{`${name}: ${t.CONTACT.quality[quality]}`}</title>
      <Dot name={name} quality={quality} radius={29} />
      <text x={label.labelX} y={label.labelY} textAnchor={label.anchor}>
        {name}
      </text>
    </g>
  )
}

function Electrode({ name, quality }: { name: ElectrodeName; quality: ElectrodeQuality }) {
  const place = PLACES[name]
  return (
    <g className={`electrode electrode-${quality}`} data-testid={`electrode-${name}`} data-quality={quality}>
      <Dot name={name} quality={quality} radius={22} />
      <text x={place.labelX} y={place.labelY} textAnchor={place.anchor}>
        <tspan className="electrode-name">{t.CONTACT.names[name]}</tspan>
        <tspan className="electrode-state" x={place.labelX} dy="25">
          {t.CONTACT.quality[quality]}
        </tspan>
      </text>
    </g>
  )
}

function summaryOf(electrodes: readonly ElectrodeView[]): string {
  const states = ELECTRODE_ORDER.map((name) => `${name}: ${t.CONTACT.quality[qualityOf(electrodes, name)]}`).join(', ')
  return `${t.CONTACT.title}. ${states}`
}

/** Настройка стенда: маленькая схема слева и одна строка справа. */
export function CompactContactMap({ electrodes }: { electrodes: readonly ElectrodeView[] }) {
  return (
    <div className="contact-compact" data-testid="contact-map">
      <svg className="contact-head" viewBox="72 8 416 362" role="img" aria-label={summaryOf(electrodes)}>
        <HeadOutline />
        {ELECTRODE_ORDER.map((name) => (
          <CompactElectrode key={name} name={name} quality={qualityOf(electrodes, name)} />
        ))}
      </svg>
      <p className="contact-line" data-testid="contact-hint" aria-live="polite">
        {contactLine(electrodes)}
      </p>
    </div>
  )
}

export function ContactMap({ electrodes }: { electrodes: readonly ElectrodeView[] }) {
  return (
    <div className="contact" data-testid="contact-map">
      <p className="contact-title">{t.CONTACT.title}</p>
      <svg className="contact-head" viewBox="-24 8 608 384" role="img" aria-label={summaryOf(electrodes)}>
        <HeadOutline />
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

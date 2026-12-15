// Схема головы с шестью электродами: порядок, значки, одна короткая строка, предупреждение.
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibratingState } from './calibration.ts'
import { calibrating, eegStep, step } from './calibrationFixtures.ts'
import { ContactMap } from './ContactMap.tsx'
import { badBack, contactLine, ELECTRODE_ORDER, PLACES } from './electrodes.ts'
import { SensorList } from './SensorList.tsx'
import type { Command, ElectrodeName, ElectrodeQuality, ElectrodeView, SensorEntry } from './types.ts'

type Marks = Partial<Record<ElectrodeName, ElectrodeQuality>>
const set = (marks: Marks = {}): ElectrodeView[] =>
  ELECTRODE_ORDER.map((name) => ({ name, quality: marks[name] ?? 'good' }))

describe('the map', () => {
  it('draws the six electrodes of the headband seen from above, nose up', () => {
    render(<ContactMap electrodes={set()} />)
    expect(screen.getAllByTestId(/^electrode-/)).toHaveLength(6)
    expect(PLACES.Fp1[1]).toBeLessThan(0)
    expect(PLACES.O1[1]).toBeGreaterThan(0)
    expect(PLACES.T3[0]).toBeLessThan(0)
    expect(PLACES.Fp1[0]).toBeLessThan(PLACES.Fp2[0])
    expect(PLACES.O1[0]).toBeLessThan(PLACES.O2[0])
  })

  it('differs by the mark and says the state in words for hover and screen readers', () => {
    render(<ContactMap electrodes={set({ O2: 'bad', T3: 'unstable', T4: 'none' })} />)
    const mark = (name: string) => screen.getByTestId(`electrode-${name}`).querySelector('path')?.getAttribute('d')
    expect(new Set(['O1', 'O2', 'T3', 'T4'].map(mark)).size).toBe(4)
    expect(screen.getByTestId('electrode-O2').querySelector('title')?.textContent).toBe('O2: плохо')
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('T3: неустойчиво')
  })

  it.each([
    [set(), 'Все электроды сидят хорошо'],
    [set({ T4: 'unstable', O2: 'bad' }), 'Поправьте: сзади справа, справа у уха. Раздвиньте волосы и прижмите.'],
    [[] as ElectrodeView[], 'Нет данных: подождите несколько секунд.'],
    [
      set({ Fp1: 'bad', Fp2: 'bad', T3: 'bad', T4: 'bad', O1: 'bad', O2: 'bad' }),
      'Поправьте все: наденьте повязку плотнее.',
    ],
  ])('says one short line', (electrodes, line) => {
    expect(contactLine(electrodes)).toBe(line)
    render(<ContactMap electrodes={electrodes} />)
    expect(screen.getByTestId('contact-hint').textContent).toBe(line)
  })

  it('warns only about the back electrodes', () => {
    expect(badBack(set({ Fp1: 'bad', T3: 'bad' }))).toBe(false)
    expect(badBack(set({ O1: 'bad' }))).toBe(true)
    expect(badBack(set({ O2: 'unstable' }))).toBe(false)
  })
})

const headband = (over: Partial<SensorEntry>): SensorEntry => ({
  id: 'NP',
  name: 'NeuroPlay-6C (0212)',
  kind: 'lsl',
  serial: 'NP',
  address: 'NP',
  rssi: null,
  in_range: true,
  age_s: 0,
  role: 'eeg',
  link: 'connected',
  battery: null,
  contact: null,
  signal: true,
  level: null,
  error: null,
  electrodes: set(),
  ...over,
})

describe('the setup screen', () => {
  const list = (entry: SensorEntry) => (
    <SensorList sensors={{ phase: 'scanning', error: null, devices: [entry] }} roles={['eeg']} send={vi.fn()} />
  )

  it('shows the compact map in the block of the connected stream and follows updates', () => {
    const { rerender } = render(list(headband({ electrodes: set({ O1: 'bad' }) })))
    expect(screen.getByTestId('role-eeg').contains(screen.getByTestId('contact-map'))).toBe(true)
    expect(screen.getByTestId('contact-hint').textContent).toContain('Поправьте: сзади слева.')
    rerender(list(headband({})))
    expect(screen.getByTestId('electrode-O1').getAttribute('data-quality')).toBe('good')
  })

  it.each([
    ['not connected yet', { link: 'connecting' as const }],
    ['no assessment', { electrodes: null }],
  ])('shows no map when %s', (_name, over) => {
    render(list(headband(over)))
    expect(screen.queryByTestId('contact-map')).toBeNull()
  })
})

describe('the explanation before the EEG step', () => {
  const send = vi.fn<(command: Command) => void>()
  const intro = (electrodes: ElectrodeView[] | null | undefined): CalibratingState =>
    calibrating({ stage: 'intro', current: 'eeg', steps: [step({ status: 'done' }), eegStep({ stage: 'intro' })], electrodes })
  const view = (state: CalibratingState) => (
    <CalibrationScreen state={state} discipline="darts" config={{ url: 'http://127.0.0.1:1', token: 'abcdefgh' }} send={send} />
  )

  it('shows the map next to the start button without a warning when the contact is good', () => {
    render(view(intro(set())))
    expect(screen.getByTestId('contact-map')).toBeTruthy()
    expect(screen.queryByTestId('contact-warning')).toBeNull()
  })

  it('warns about a bad back electrode but does not block the start', () => {
    render(view(intro(set({ O2: 'bad' }))))
    expect(screen.getByTestId('contact-warning').textContent).toContain('O1, O2')
    const button = screen.getByRole('button', { name: 'Начать' }) as HTMLButtonElement
    expect(button.disabled).toBe(false)
    expect(document.activeElement).toBe(button)
    fireEvent.click(button)
    expect(send).toHaveBeenCalledWith({ action: 'calibration_begin' })
  })

  it.each([null, undefined])('starts without a map when there is no assessment (%s)', (electrodes) => {
    render(view(intro(electrodes)))
    expect(screen.queryByTestId('contact-map')).toBeNull()
    expect(screen.getByRole('button', { name: 'Начать' })).toBeTruthy()
  })
})

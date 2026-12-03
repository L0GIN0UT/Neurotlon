// Посадка электродов: модель подсказок, схема головы, экран настройки и экран перед калибровкой.
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibratingState } from './calibration.ts'
import { calibrating, eegStep, step } from './calibrationFixtures.ts'
import { CompactContactMap, ContactMap } from './ContactMap.tsx'
import { badBack, contactHints, contactLine, qualityOf } from './electrodes.ts'
import { SensorList } from './SensorList.tsx'
import type { Command, ElectrodeView, SensorEntry } from './types.ts'

type Quality = ElectrodeView['quality']

const set = (over: Partial<Record<ElectrodeView['name'], [Quality, ElectrodeView['reason']?]>> = {}): ElectrodeView[] =>
  (['O1', 'O2', 'T3', 'T4'] as const).map((name) => {
    const [quality, reason] = over[name] ?? ['good']
    return reason ? { name, quality, reason } : { name, quality }
  })

const NONE = set({ O1: ['none'], O2: ['none'], T3: ['none'], T4: ['none'] })

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('hints for the volunteer', () => {
  it('says that everything is fine', () => {
    expect(contactHints(set())).toEqual(['Все электроды сидят хорошо.'])
  })

  it('names the back right electrode and what to do with it', () => {
    expect(contactHints(set({ O2: ['bad', 'mains'] }))).toEqual([
      'Раздвиньте волосы под правым задним электродом и прижмите ободок.',
    ])
  })

  it.each([
    ['rail', /левым задним электродом.*касался кожи/],
    ['offset', /левым задним/],
    ['flat', /Нет сигнала.*левого заднего/],
    ['noise', /неподвижно.*левого заднего/],
  ] as const)('explains the reason %s', (reason, expected) => {
    expect(contactHints(set({ O1: ['bad', reason] }))[0]).toMatch(expected)
  })

  it('puts the worst first, back electrodes before side ones, at most two lines', () => {
    const hints = contactHints(set({ T3: ['bad', 'mains'], O1: ['unstable', 'mains'], T4: ['bad', 'mains'], O2: ['bad', 'mains'] }))
    expect(hints).toHaveLength(2)
    expect(hints[0]).toContain('правым задним')
    expect(hints[1]).toContain('левым боковым')
  })

  it('suspects the forehead electrodes when all four are bad', () => {
    const bad: [Quality, ElectrodeView['reason']] = ['bad', 'mains']
    expect(contactHints(set({ O1: bad, O2: bad, T3: bad, T4: bad }))[0]).toMatch(/на лбу/)
  })

  it('waits for data', () => {
    expect(contactHints(NONE)).toEqual(['Нет данных от датчика: подождите несколько секунд.'])
  })

  it('never mentions the brain or hands', () => {
    const reasons = ['flat', 'rail', 'offset', 'mains', 'noise'] as const
    for (const reason of reasons) {
      for (const name of ['O1', 'O2', 'T3', 'T4'] as const) {
        expect(contactHints(set({ [name]: ['bad', reason] })).join(' ')).not.toMatch(/мозг|рук/i)
      }
    }
  })

  it('reports only a bad back electrode as a reason to warn', () => {
    expect(badBack(set({ T3: ['bad', 'mains'], O1: ['unstable', 'mains'] }))).toBe(false)
    expect(badBack(set({ O2: ['bad', 'rail'] }))).toBe(true)
    expect(badBack(NONE)).toBe(false)
  })

  it('treats a missing electrode as no data', () => {
    expect(qualityOf([], 'O1')).toBe('none')
  })
})

describe('the head map', () => {
  it('shows the four electrodes with words, not only colour', () => {
    render(<ContactMap electrodes={set({ O2: ['bad', 'mains'], T3: ['unstable', 'noise'], T4: ['none'] })} />)
    const text = (name: string) => screen.getByTestId(`electrode-${name}`).textContent
    expect(text('O1')).toContain('Хорошо')
    expect(text('O2')).toContain('Плохо')
    expect(text('T3')).toContain('T3 (T7)')
    expect(text('T3')).toContain('Неустойчиво')
    expect(text('T4')).toContain('T4 (T8)')
    expect(text('T4')).toContain('Нет данных')
    expect(screen.getByTestId('electrode-O2').getAttribute('data-quality')).toBe('bad')
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('O2: Плохо')
  })

  it('keeps the forehead electrodes grey and unrated', () => {
    render(<ContactMap electrodes={set()} />)
    const forehead = screen.getByTestId('electrode-forehead')
    expect(forehead.getAttribute('data-quality')).toBe('none')
    expect(forehead.textContent).toContain('не оцениваются')
    expect(screen.queryAllByTestId(/^electrode-(?!forehead)/)).toHaveLength(4)
  })

  it('has a live hint under the map', () => {
    const { rerender } = render(<ContactMap electrodes={set({ O2: ['bad', 'mains'] })} />)
    const hint = screen.getByTestId('contact-hint')
    expect(hint.getAttribute('aria-live')).toBe('polite')
    expect(hint.textContent).toContain('правым задним')
    rerender(<ContactMap electrodes={set()} />)
    expect(screen.getByTestId('contact-hint').textContent).toBe('Все электроды сидят хорошо.')
  })
})

describe('the compact map of the setup screen', () => {
  it('shows only names and marks, keeping the words for hover and screen readers', () => {
    render(<CompactContactMap electrodes={set({ O2: ['bad', 'mains'], T3: ['unstable', 'noise'] })} />)
    const o2 = screen.getByTestId('electrode-O2')
    expect(o2.querySelector('text')?.textContent).toBe('O2')
    expect(o2.querySelector('title')?.textContent).toBe('O2: Плохо')
    expect(screen.getByTestId('electrode-T3').querySelector('text')?.textContent).toBe('T3')
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('T3: Неустойчиво')
    expect(screen.queryByTestId('electrode-forehead')).toBeNull()
    expect(screen.queryByText('Посадка электродов')).toBeNull()
  })

  it('differs by the mark, not only by colour', () => {
    render(<CompactContactMap electrodes={set({ O2: ['bad', 'mains'], T3: ['unstable', 'noise'] })} />)
    const mark = (name: string) => screen.getByTestId(`electrode-${name}`).querySelector('path')?.getAttribute('d')
    expect(new Set(['O1', 'O2', 'T3'].map(mark)).size).toBe(3)
  })

  it.each([
    [set(), 'Электроды сидят хорошо'],
    [set({ T4: ['unstable', 'noise'], O2: ['bad', 'mains'] }), 'Поправьте: правый задний, правый боковой. Раздвиньте волосы и прижмите.'],
    [NONE, 'Нет данных: подождите несколько секунд.'],
    [set({ O1: ['bad'], O2: ['bad'], T3: ['bad'], T4: ['bad'] }), 'Поправьте все: проверьте лоб и затяните ободок.'],
  ])('says one short line', (electrodes, line) => {
    expect(contactLine(electrodes)).toBe(line)
    render(<CompactContactMap electrodes={electrodes} />)
    expect(screen.getByTestId('contact-hint').textContent).toBe(line)
  })
})

const brainbit = (over: Partial<SensorEntry>): SensorEntry => ({
  id: 'AA:01',
  name: 'BrainBit',
  kind: 'brainbit',
  serial: 'BB-1',
  address: 'AA:01',
  rssi: -50,
  in_range: true,
  age_s: 0,
  role: 'eeg',
  link: 'connected',
  battery: 80,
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

  it('shows the map in the block of a connected headband and follows updates', () => {
    const { rerender } = render(list(brainbit({ electrodes: set({ O1: ['bad', 'mains'] }) })))
    expect(screen.getByTestId('role-eeg').contains(screen.getByTestId('contact-map'))).toBe(true)
    expect(screen.getByTestId('contact-hint').textContent).toContain('Поправьте: левый задний.')
    expect(screen.queryByTestId('electrode-forehead')).toBeNull()
    expect(screen.getByTestId('electrode-O1').getAttribute('data-quality')).toBe('bad')
    rerender(list(brainbit({})))
    expect(screen.getByTestId('electrode-O1').getAttribute('data-quality')).toBe('good')
  })

  it.each([
    ['not connected yet', { link: 'connecting' as const }],
    ['an old core without the field', { electrodes: undefined }],
    ['no assessment', { electrodes: null }],
  ])('shows no map when %s', (_name, over) => {
    render(list(brainbit(over)))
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
    render(view(intro(set({ O2: ['bad', 'mains'] }))))
    expect(screen.getByTestId('contact-warning').textContent).toContain('«Начать»')
    const button = screen.getByRole('button', { name: 'Начать' }) as HTMLButtonElement
    expect(button.disabled).toBe(false)
    expect(document.activeElement).toBe(button)
    fireEvent.click(button)
    expect(send).toHaveBeenCalledWith({ action: 'calibration_begin' })
  })

  it('updates live', () => {
    const { rerender } = render(view(intro(set({ O2: ['bad', 'mains'] }))))
    rerender(view(intro(set())))
    expect(screen.queryByTestId('contact-warning')).toBeNull()
  })

  it.each([null, undefined])('looks as before without an assessment (%s)', (electrodes) => {
    render(view(intro(electrodes)))
    expect(screen.queryByTestId('contact-map')).toBeNull()
    expect(screen.getByRole('button', { name: 'Начать' })).toBeTruthy()
  })
})

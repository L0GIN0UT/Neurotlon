import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SetupScreen } from './SetupScreen.tsx'
import type { StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

const FOLDER = 'D:/station/data/recordings'

const setup = (sensors = 'hardware', record = false): SetupState => ({
  kind: 'setup',
  phase: 'form',
  error: null,
  discipline: 'pong',
  players_needed: 2,
  form: {
    server_url: 'https://h',
    game_path: '',
    ca_file: '',
    camera: '',
    sensors,
    circle_hold_s: 1, circle_expand_s: 3, neuroplay_path: 'x.exe',
    single_sensor: false,
    record_signals: record,
    reach_force: 0.6,
  },
  has_token: true,
  games_bundled: true,
  game: '',
  sensors_available: true,
  roles: ['emg_left', 'emg_right'],
  recordings_dir: FOLDER,
  scan: { seconds: 15, phase: 'idle', devices: [], error: null },
})

const box = () => screen.getByRole('checkbox', { name: 'Записывать сигналы (для отладки)' }) as HTMLInputElement

describe('signal recording option of the stand setup', () => {
  it('is off by default and warns about biosignals next to the folder', () => {
    render(<SetupScreen state={setup()} send={vi.fn()} />)
    expect(box().checked).toBe(false)
    const block = screen.getByTestId('record-signals')
    expect(block.textContent).toContain('Файлы содержат биосигналы участников: после отладки удалите')
    expect(block.textContent?.replace(/\u200B/g, '')).toContain(FOLDER)
  })

  it('sends the choice with the check', () => {
    const send = vi.fn()
    render(<SetupScreen state={setup()} send={send} />)
    fireEvent.click(box())
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(send.mock.calls.at(-1)?.[0]).toMatchObject({ action: 'setup_check', value: { record_signals: true } })
  })

  it('shows a saved choice', () => {
    render(<SetupScreen state={setup('hardware', true)} send={vi.fn()} />)
    expect(box().checked).toBe(true)
  })

  it.each(['emulate', ''])('is hidden without real sensors (%s)', (sensors) => {
    render(<SetupScreen state={setup(sensors)} send={vi.fn()} />)
    expect(screen.queryByTestId('record-signals')).toBeNull()
  })
})

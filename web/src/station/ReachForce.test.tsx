import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SetupScreen } from './SetupScreen.tsx'
import type { StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

const setup = (discipline: string, reach = 0.6): SetupState => ({
  kind: 'setup',
  phase: 'form',
  error: null,
  discipline,
  players_needed: 1,
  form: {
    server_url: 'https://h',
    game_path: '',
    ca_file: '',
    camera: '',
    sensors: 'hardware',
    circle_hold_s: 1, circle_expand_s: 3, neuroplay_path: 'x.exe',
    single_sensor: false,
    record_signals: false,
    reach_force: reach,
  },
  has_token: true,
  games_bundled: true,
  game: '',
  sensors_available: true,
  roles: [],
  scan: { seconds: 15, phase: 'idle', devices: [], error: null },
})

describe('reach threshold on the setup screen', () => {
  it.each(['darts', 'football'])('is offered for %s with 60 % by default', (discipline) => {
    render(<SetupScreen state={setup(discipline)} send={vi.fn()} />)
    expect(screen.getByTestId('reach-force').textContent).toContain('60 %')
  })

  it.each(['pong', ''])('is hidden for other stations (%s)', (discipline) => {
    render(<SetupScreen state={setup(discipline)} send={vi.fn()} />)
    expect(screen.queryByTestId('reach-force')).toBeNull()
  })

  it('shows a saved value, even one outside the list, and sends it unchanged', () => {
    const send = vi.fn()
    render(<SetupScreen state={setup('darts', 0.62)} send={send} />)
    expect(screen.getByTestId('reach-force').textContent).toContain('62 %')
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(send.mock.calls.at(-1)?.[0]).toMatchObject({ value: { reach_force: 0.62 } })
  })
})

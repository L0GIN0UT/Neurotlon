import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SetupScreen } from './SetupScreen.tsx'
import type { StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

const setup = (discipline = 'darts', eeg_task = 'attention', dot_speed?: string): SetupState => ({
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
    eeg_task,
    dot_speed,
    single_sensor: false,
    record_signals: false,
    reach_force: 0.6,
  },
  has_token: true,
  games_bundled: true,
  game: '',
  sensors_available: true,
  roles: ['eeg', 'emg'],
  scan: { seconds: 15, phase: 'idle', devices: [], error: null },
})

const field = () => screen.queryByTestId('dot-speed')

describe('dot speed option of the stand setup', () => {
  it('is the starting speed, «Очень быстрая» when the core sends nothing', () => {
    render(<SetupScreen state={setup()} send={vi.fn()} />)
    expect(field()?.textContent).toContain('Начальная скорость точки')
    expect(field()?.textContent).toContain('Очень быстрая')
    expect(field()?.textContent).toContain('точка ускоряется сама')
  })

  it('sends the chosen speed with the check', () => {
    const send = vi.fn()
    render(<SetupScreen state={setup('darts', 'attention', 'calm')} send={send} />)
    fireEvent.click(screen.getByRole('combobox', { name: 'Начальная скорость точки' }))
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['Спокойная', 'Быстрая', 'Очень быстрая'])
    fireEvent.click(screen.getByRole('option', { name: 'Очень быстрая' }))
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(send).toHaveBeenLastCalledWith(
      expect.objectContaining({ action: 'setup_check', value: expect.objectContaining({ dot_speed: 'very_fast' }) }),
    )
  })

  it.each([
    ['darts', 'count'],
    ['football', 'attention'],
    ['pong', 'attention'],
  ])('is hidden for %s with the task %s', (discipline, task) => {
    render(<SetupScreen state={setup(discipline, task)} send={vi.fn()} />)
    expect(field()).toBeNull()
  })
})

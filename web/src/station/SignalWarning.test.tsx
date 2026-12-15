import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { calibrating } from './calibrationFixtures.ts'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import { SensorList } from './SensorList.tsx'
import { signalWarning } from './sensorModel.ts'
import type { SensorEntry, SensorView } from './types.ts'

const emg = (over: Partial<SensorView> = {}): SensorView => ({
  signal: 'emg',
  title: 'ЭМГ',
  status: 'connected',
  state: 'connected',
  battery: 61,
  ...over,
})

const show = (sensors: SensorView[]) =>
  render(
    <CalibrationScreen
      state={calibrating({ sensors })}
      discipline="darts"
      config={{ url: '', token: 't' }}
      send={vi.fn()}
    />,
  )

describe('signalWarning', () => {
  it('names the share of delivered packets for a poor or bad link', () => {
    expect(signalWarning('bad', 0.52)).toBe('Плохая связь с датчиком ЭМГ: доходит 52 %')
    expect(signalWarning('poor', 0.864)).toBe('Плохая связь с датчиком ЭМГ: доходит 86 %')
    expect(signalWarning('bad', null)).toBe('Плохая связь с датчиком ЭМГ')
  })

  it('asks to check the electrodes for a flat signal and stays quiet otherwise', () => {
    expect(signalWarning('flat', 0.5)).toMatch(/^Нет сигнала с датчика\. .*замените электроды$/)
    expect(signalWarning('rail', null)).toMatch(/^Плохой сигнал датчика\. .*замените электроды$/)
    expect(signalWarning('ok', 1)).toBeNull()
    expect(signalWarning(undefined, undefined)).toBeNull()
    expect(signalWarning('something new', 0.1)).toBeNull()
  })
})

describe('signalWarning for EEG and recovery', () => {
  it('names the EEG sensor and says the bridge is restoring the link', () => {
    expect(signalWarning('bad', 0.51, 'ЭЭГ')).toBe('Плохая связь с датчиком ЭЭГ: доходит 51 %')
    expect(signalWarning('recovering', null, 'ЭЭГ')).toBe('Восстанавливаем связь с датчиком ЭЭГ…')
  })

  it('shows the EEG link warning on the calibration screen', () => {
    show([emg(), emg({ signal: 'eeg', title: 'ЭЭГ', quality: 'bad', delivery: 0.5 })])
    expect(screen.getByTestId('signal-warnings').textContent).toBe('Плохая связь с датчиком ЭЭГ: доходит 50 %')
  })
})

describe('sensor the bridge could not restore', () => {
  const text = 'Связь с датчиком не восстановилась: выключите и включите датчик'

  it('replaces the link warning with what the volunteer has to do', () => {
    expect(signalWarning('recovering', null, 'ЭЭГ', true)).toBe(text)
    expect(signalWarning('bad', 0.2, 'ЭЭГ', true)).toBe(text)
  })

  it('names the sensor on the calibration screen', () => {
    show([emg(), emg({ signal: 'eeg', title: 'ЭЭГ', state: 'disconnected', quality: 'bad', gave_up: true })])
    expect(screen.getByTestId('signal-warnings').textContent).toContain(text)
    expect(screen.getByTestId('signal-warnings').textContent).toContain('ЭЭГ')
  })
})

describe('calibration screen', () => {
  it('warns the volunteer about a bad link', () => {
    show([emg({ quality: 'bad', delivery: 0.52 })])
    expect(screen.getByTestId('signal-warnings').textContent).toBe('Плохая связь с датчиком ЭМГ: доходит 52 %')
  })

  it('names the sensor when there are two of them', () => {
    show([
      emg({ signal: 'emg_left', title: 'левый' }),
      emg({ signal: 'emg_right', title: 'правый', quality: 'flat', delivery: null }),
    ])
    expect(screen.getByTestId('signal-warnings').textContent).toMatch(/^Датчик правый\. Нет сигнала с датчика\. /)
  })

  it('shows nothing while the signal is fine', () => {
    show([emg()])
    expect(screen.queryByTestId('signal-warnings')).toBeNull()
  })
})

describe('setup sensor list', () => {
  it('shows the warning under the assigned sensor', () => {
    const entry: SensorEntry = {
      id: 'A',
      name: 'Callibri',
      kind: 'callibri',
      serial: 'CA-1',
      address: 'A',
      rssi: -60,
      in_range: true,
      age_s: 0,
      role: 'emg',
      link: 'connected',
      battery: 80,
      contact: true,
      signal: true,
      level: 0.1,
      error: null,
      quality: 'bad',
      delivery: 0.5,
    }
    render(<SensorList sensors={{ phase: 'scanning', error: null, devices: [entry] }} roles={['emg']} send={vi.fn()} />)
    expect(screen.getByText('Плохая связь с датчиком ЭМГ: доходит 50 %')).toBeTruthy()
  })
})

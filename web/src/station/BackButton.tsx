import { Icon } from './Icon.tsx'
import * as t from './texts.ts'
import type { Command } from './types.ts'

export function BackButton({ send }: { send: (command: Command) => void }) {
  return (
    <button type="button" className="ghost calib-back" onClick={() => send({ action: 'back' })}>
      <Icon name="back" />
      {t.BACK}
    </button>
  )
}

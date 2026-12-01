// How states, verdicts and checks are marked. A tone always comes with an icon and a word
// (design principle 10): colour is never the only signal.

export type Tone = 'good' | 'warn' | 'bad' | 'info' | 'quiet'

export function stateTone(state: string): Tone {
  switch (state) {
    case 'running':
    case 'finished':
      return 'good'
    case 'waiting':
    case 'starting':
    case 'paused':
    case 'suspended':
      return 'info'
    case 'stuck_starting':
    case 'restarting':
    case 'failed':
      return 'bad'
    default:
      return 'quiet'
  }
}

export const VERDICT_LABELS: Record<string, string> = {
  working_well: 'Working well',
  waiting_on_cpu: 'Waiting on the CPU',
  waiting_on_data: 'Waiting on data',
  too_big_a_gpu: 'Too big a GPU',
  idle: 'Idle',
  held_not_started: 'Held but not started',
}

/** The verdict's name, or "As expected for <tool>" when its tool's profile judged it (the
 * server says so in `title`). */
export function verdictLabel(name: string, title?: string | null): string {
  return title ?? VERDICT_LABELS[name] ?? name.replaceAll('_', ' ')
}

export function verdictTone(name: string): Tone {
  if (name === 'working_well') return 'good'
  if (name === 'held_not_started' || name === 'idle') return 'bad'
  return 'warn'
}

export function checkTone(status: 'pass' | 'warn' | 'fail' | null): Tone {
  return status === 'pass' ? 'good' : status === 'warn' ? 'warn' : status === 'fail' ? 'bad' : 'quiet'
}

export function healthWords(status: 'pass' | 'warn' | 'fail' | null): string {
  return status === 'pass'
    ? 'healthy'
    : status === 'warn'
      ? 'a check needs a look'
      : status === 'fail'
        ? 'a check failed'
        : 'not checked yet'
}

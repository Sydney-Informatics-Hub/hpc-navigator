import type { ProjectUsageOut } from '../api/generated'
import { gpus } from './format'

/** "3 of 4 GPUs in use", for the status strip. */
export function usageWords(u: ProjectUsageOut): string | null {
  if (u.gpu_in_use === null) return u.gpu_quota === null ? null : `quota ${gpus(u.gpu_quota)} GPUs`
  return u.gpu_quota === null
    ? `${gpus(u.gpu_in_use)} GPUs in use`
    : `${gpus(u.gpu_in_use)} of ${gpus(u.gpu_quota)} GPUs in use`
}

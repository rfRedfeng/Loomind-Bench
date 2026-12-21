import type { UsageProjectionEntry } from '../actions';
import { metricStatusText } from './metricDisplay';

export function usageStatus(entry: UsageProjectionEntry): string {
  return metricStatusText(entry, { sourceLabel: 'AI 用量', usageModule: true });
}

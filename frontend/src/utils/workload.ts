import type { WorkloadDataPoint } from '../components/ui/WorkloadChart'

export interface TelemetryEntry {
  recorded_at: string
  training_load?: number | null
}

/**
 * Group telemetry records by date (chronological) and compute rolling
 * 7-entry acute load, 28-entry chronic baseline, and ACWR ratio.
 */
export function buildWorkloadSeries(records: TelemetryEntry[]): WorkloadDataPoint[] | undefined {
  if (!records || records.length === 0) return undefined

  // Aggregate daily loads (average if multiple athletes on the same day, or sum per athlete)
  const byDate = new Map<string, number[]>()
  for (const r of records) {
    if (!r.recorded_at || r.training_load == null) continue
    const list = byDate.get(r.recorded_at) || []
    list.push(Number(r.training_load))
    byDate.set(r.recorded_at, list)
  }

  const sortedDates = Array.from(byDate.keys()).sort()
  if (sortedDates.length === 0) return undefined

  const dailyLoads = sortedDates.map((d) => {
    const vals = byDate.get(d)!
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length
    return { date: d, load: avg }
  })

  const series: WorkloadDataPoint[] = dailyLoads.map((entry, idx) => {
    const acuteSlice = dailyLoads.slice(Math.max(0, idx - 6), idx + 1)
    const chronicSlice = dailyLoads.slice(Math.max(0, idx - 27), idx + 1)
    const acuteLoad = Math.round(
      acuteSlice.reduce((s, x) => s + x.load, 0) / acuteSlice.length
    )
    const chronicLoad = Math.round(
      chronicSlice.reduce((s, x) => s + x.load, 0) / chronicSlice.length
    )
    const acwr = chronicLoad > 0 ? Number((acuteLoad / chronicLoad).toFixed(2)) : 1.0
    return {
      date: entry.date.slice(5), // MM-DD for compact X-axis labels
      acuteLoad,
      chronicLoad,
      acwr,
    }
  })

  return series.slice(-14)
}

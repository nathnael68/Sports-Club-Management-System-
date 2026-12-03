const FIELD_LABELS: Record<string, string> = {
  jersey_number: 'Jersey Number (1–99)',
  height_cm: 'Height in cm (51–249)',
  weight_kg: 'Weight in kg (21–199)',
  date_of_birth: 'Date of Birth',
  email: 'Email',
  full_name: 'Full Name',
  password: 'Password',
  duration_min: 'Duration (min)',
  rpe: 'RPE (1–10)',
}

/**
 * Safely extract a human-readable string from Axios / FastAPI errors.
 * Prevents React crashes ("Objects are not valid as a React child") when
 * FastAPI returns 422 Pydantic validation arrays `detail: [{ loc, msg, ... }]`.
 */
export function formatApiError(err: any, fallback = 'An unexpected error occurred'): string {
  const detail = err?.response?.data?.detail

  if (typeof detail === 'string' && detail.trim()) {
    return detail
  }

  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item: any) => {
        if (typeof item === 'string') return item
        if (item && typeof item === 'object') {
          const rawField = Array.isArray(item.loc) ? String(item.loc[item.loc.length - 1] ?? '') : ''
          const label = FIELD_LABELS[rawField] || rawField
          const msg = typeof item.msg === 'string' ? item.msg : JSON.stringify(item)
          return label && label !== 'body' ? `${label}: ${msg}` : msg
        }
        return String(item)
      })
      .join(' · ')
  }

  if (detail && typeof detail === 'object') {
    if (typeof detail.msg === 'string') return detail.msg
    if (typeof detail.message === 'string') return detail.message
    try {
      return JSON.stringify(detail)
    } catch {
      return fallback
    }
  }

  if (typeof err?.message === 'string' && err.message.trim()) {
    return err.message
  }

  return fallback
}

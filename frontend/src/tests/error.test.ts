import { describe, it, expect } from 'vitest'
import { formatApiError } from '../utils/error'

describe('formatApiError', () => {
  it('converts FastAPI 422 Pydantic validation detail array into a readable string', () => {
    const err = {
      response: {
        status: 422,
        data: {
          detail: [
            {
              type: 'greater_than',
              loc: ['body', 'height_cm'],
              msg: 'Input should be greater than 50',
              input: 1.8,
              ctx: { gt: 50 },
            },
          ],
        },
      },
    }
    const msg = formatApiError(err, 'Error creating athlete')
    expect(typeof msg).toBe('string')
    expect(msg).toContain('Height in cm (51–249): Input should be greater than 50')
  })

  it('passes through standard FastAPI HTTPException string detail', () => {
    const err = {
      response: {
        status: 400,
        data: { detail: 'Email already registered' },
      },
    }
    expect(formatApiError(err, 'Fallback')).toBe('Email already registered')
  })
})

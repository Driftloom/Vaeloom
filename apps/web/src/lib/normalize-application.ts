import type { ApplicationResponse } from '@/lib/api-client';

/**
 * Re-attach the snake_case aliases the applications board renders.
 *
 * `api.request` camelCases every response body (`transformKeys`, api.ts), but
 * `ApplicationResponse` — like the wire contract — names its date and id
 * fields in snake_case. Reads of `created_at` / `submitted_at` /
 * `job_external_id` were therefore always `undefined` at runtime, so the
 * application card showed "Created —" for every application and the job-id
 * title fallback never fired. The metadata object is unaffected (its keys are
 * single words), which is why only the dates and the id went dark.
 */
export function normalizeApplication(app: ApplicationResponse): ApplicationResponse {
  const wire = app as unknown as Record<string, unknown>;
  const alias = <K extends 'created_at' | 'submitted_at' | 'outcome_at' | 'job_external_id'>(
    key: K,
    camelKey: string,
  ): ApplicationResponse[K] => (app[key] ?? wire[camelKey]) as ApplicationResponse[K];

  return {
    ...app,
    created_at: alias('created_at', 'createdAt'),
    submitted_at: alias('submitted_at', 'submittedAt'),
    outcome_at: alias('outcome_at', 'outcomeAt'),
    job_external_id: alias('job_external_id', 'jobExternalId'),
  };
}

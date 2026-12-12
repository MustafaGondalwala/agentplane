/**
 * When true, project Health reads the E1 mock (hold U1b until GET /v1/projects/{p}/health ships).
 * Tickets always use the live list; overlay fills short_id/stale/links only — never module.
 * Flip Health to false when E1 lands.
 */
export const USE_READ_MOCKS = true;

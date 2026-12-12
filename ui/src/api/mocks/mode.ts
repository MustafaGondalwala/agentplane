/**
 * Per-read mock switches — do not share one flag across Health and Knowledge.
 * Tickets always use the live list; overlay fills short_id/stale/links only — never module.
 */

/** Flip false when GET /v1/projects/{p}/health ships (E1 / U1b). */
export const USE_HEALTH_MOCKS = true;

/** Flip false when GET /v1/projects/{p}/knowledge ships. Independent of Health. */
export const USE_KNOWLEDGE_MOCKS = true;

/** Ticket short_id/stale/links overlay until those API fields ship. */
export const USE_TICKET_MOCK_OVERLAY = true;

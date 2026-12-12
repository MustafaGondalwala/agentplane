/**
 * Per-read mock switches — do not share one flag across Health and Knowledge.
 * Tickets always use the live list; overlay fills stale/task/PR/knowledge links only —
 * never module or short_id (both live after E1).
 */

/** Off since U1b: the Health page reads GET /v1/projects/{p}/health. */
export const USE_HEALTH_MOCKS = false;

/** Flip false when GET /v1/projects/{p}/knowledge ships. Independent of Health. */
export const USE_KNOWLEDGE_MOCKS = true;

/** Ticket stale/task/PR/knowledge overlay until those API fields ship. */
export const USE_TICKET_MOCK_OVERLAY = true;

/**
 * Per-read mock switches — do not share one flag across Health and Knowledge.
 * Tickets always use the live list; overlay fills stale/task/PR/knowledge links only —
 * never module or short_id (both live after E1).
 */

/** Flip false for U1b: GET /v1/projects/{p}/health shipped in E1 (#67). */
export const USE_HEALTH_MOCKS = true;

/** Flip false when GET /v1/projects/{p}/knowledge ships. Independent of Health. */
export const USE_KNOWLEDGE_MOCKS = true;

/** Ticket stale/task/PR/knowledge overlay until those API fields ship. */
export const USE_TICKET_MOCK_OVERLAY = true;

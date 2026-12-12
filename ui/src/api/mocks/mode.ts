/**
 * When true, project Health and Knowledge read mocks (hold live wiring until those routes ship).
 * Tickets always use the live list; overlay fills short_id/stale/links only — never module.
 * Flip Health to false when E1 lands; flip Knowledge when GET /v1/projects/{p}/knowledge lands.
 */
export const USE_READ_MOCKS = true;

/**
 * When true, project Health reads the E1 mock (GET /v1/projects/{p}/health is not live yet).
 * Tickets always use live list/concerns routes; mock overlays only fill missing lane-E fields.
 * Flip to false when E1 /health ships.
 */
export const USE_READ_MOCKS = true;

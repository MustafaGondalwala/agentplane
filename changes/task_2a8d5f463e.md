kind: fixed
MCP over HTTP follows the protocol. A notification (such as notifications/initialized) gets HTTP 202 with an empty body instead of an error answer, and the X-AgentPlane-Agent header is read whatever its letter case.

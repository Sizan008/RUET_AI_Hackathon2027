"""Interactive examples for the raw JSON endpoint in Swagger UI."""

START = {
    "session_id": "swagger-demo",
    "seq": 1,
    "type": "SESSION_START",
    "ts": "2026-12-10T20:00:00+06:00",
    "received_at": "2026-12-10T20:00:00+06:00",
    "config": {
        "night_start": "2026-12-10T20:00:00+06:00",
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
        "rules": {
            "version": "v1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [],
        },
    },
}

END = {
    "session_id": "swagger-demo",
    "seq": 2,
    "type": "SESSION_END",
    "ts": "2026-12-10T20:01:00+06:00",
    "received_at": "2026-12-10T20:01:00+06:00",
}

DECIDE_REQUEST = {
    "required": True,
    "content": {
        "application/json": {
            "schema": {"type": "object", "additionalProperties": True},
            "examples": {
                "start": {"summary": "1. Start a session", "value": START},
                "end": {"summary": "2. End the same session", "value": END},
            },
        },
    },
}

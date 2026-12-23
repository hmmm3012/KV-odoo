# Yard queue read route

Read when: implementing site-wide attendance questions for odoo-agent B2.

## Route

`GET /attendance/yard-queue`

Read-only. Same Bearer JWT and `with_user(odoo_uid)` gate as the other bridge routes. No writes.

## Query

| Param | Required | Meaning |
|---|---|---|
| `date` | yes | Vietnam calendar day `YYYY-MM-DD` |
| `yard` | no | Yard name. If omitted and the user has exactly one authorized yard, that yard is used. If omitted and the user has several yards, `400 invalid_input`. |
| `filter` | no | `needs_action` (default), `missing_checkout`, `overtime_pending`, `working`, or `all` |
| `limit` | no | Default 25, max 200 (50 before 19.0.1.12.0) |
| `offset` | no | Rows to skip, default 0. Send back `next_offset` to read the next page |

## Filters

- `needs_action`: `session_state` in `pending_review` or `modification_pending`, or `exception_code=missing_checkout`, or missing `check_out`, or `overtime_state=pending_captain`
- `missing_checkout`: missing `check_out` or `exception_code=missing_checkout`
- `overtime_pending`: `overtime_state=pending_captain`
- `working`: checked in and not checked out (the rule of `work_status` `at_work`). For today it covers check-ins of the last 24 hours, so a night shift from yesterday is included and an older forgotten check-out is not. For another day it covers that day only
- `all`: every visible shift that day at the yard

## Response

```json
{
  "yard": "Bai A",
  "date": "2026-12-20",
  "filter": "needs_action",
  "truncated": false,
  "offset": 0,
  "next_offset": null,
  "shifts": []
}
```

`truncated` is true when more rows follow; `next_offset` is then the next offset, otherwise null.

Each shift uses the existing serialized attendance fields plus `exception_code` and `missing_checkout`.

## Permissions

A yard outside the captain's authorized departments is `403 forbidden`. Search runs as the delegated user, so record rules still apply. Officers and system users keep their existing unrestricted yard access.

## Out of scope

No write route. No staging or production deploy in this change.

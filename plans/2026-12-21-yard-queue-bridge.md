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
| `filter` | no | `needs_action` (default), `missing_checkout`, `overtime_pending`, or `all` |
| `limit` | no | Default 25, max 50 |

## Filters

- `needs_action`: `session_state` in `pending_review` or `modification_pending`, or `exception_code=missing_checkout`, or missing `check_out`, or `overtime_state=pending_captain`
- `missing_checkout`: missing `check_out` or `exception_code=missing_checkout`
- `overtime_pending`: `overtime_state=pending_captain`
- `all`: every visible shift that day at the yard

## Response

```json
{
  "yard": "Bai A",
  "date": "2026-12-20",
  "filter": "needs_action",
  "truncated": false,
  "shifts": []
}
```

Each shift uses the existing serialized attendance fields plus `exception_code` and `missing_checkout`.

## Permissions

A yard outside the captain's authorized departments is `403 forbidden`. Search runs as the delegated user, so record rules still apply. Officers and system users keep their existing unrestricted yard access.

## Out of scope

No write route. No staging or production deploy in this change.

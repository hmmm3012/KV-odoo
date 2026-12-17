# HR Attendance Portal

Odoo 19 Community addon that lets employees check in and out **without Odoo user accounts**.

Employees open `/attendance` on a phone, sign in with **employee code + PIN**, and punch with GPS. Shared workplace devices keep using Odoo's standard kiosk URL. Both paths write `hr.attendance` through the same validation, locking, and audit logic.

## What was reused

- `hr.employee` identity, including `emp_code` from `hr_employee_kv` (fallback: `barcode`)
- `hr.employee.pin` as the HR-facing PIN field (digits only, already on the employee form)
- `hr.attendance` for check-in/out, GPS coordinates, IP, browser, and mode
- `_attendance_action_change()` to create/close attendance rows
- Standard kiosk (`/hr_attendance/<company-token>`) for shared devices
- Attendance officer/manager groups for HR review

The browser never talks to PostgreSQL. The frontend never receives a privileged technical account. Public routes only call `sudo()` after PIN or session checks, and only for that employee.

## Employee login

1. Open `/attendance`
2. Enter employee code (`emp_code` or badge ID) and PIN
3. Allow GPS
4. Check in / check out

Wrong employee codes and wrong PINs return the same error: `invalid_credentials`.

## PIN storage and rotation

Odoo Community stores `hr.employee.pin` in plaintext so the stock kiosk and POS cashier switch keep working. This addon also writes a **pbkdf2-sha512** hash to `attendance_pin_hash` whenever the PIN is set. The portal verifies the hash. PINs are never returned to the frontend and never written to audit events.

**Reset / rotate a PIN**

1. HR opens the employee form (Officer or User rights)
2. Enter a new numeric PIN in **Attendance PIN**
3. Save
4. The hash is rotated and existing portal sessions for that employee are revoked
5. Temporary lockouts expire on their own; they are never permanent

## GPS and workplaces

Workplaces (`hr.attendance.location`) hold coordinates and an allowed radius. If **Allow WiFi punch** is enabled, a workplace may also list **allowed public IPs** (IPv4/IPv6/CIDR): when the punch client's public IP matches, that site is used even if GPS is missing or inaccurate. Flag off or empty IP list keeps GPS-only matching. Do not put coordinates in controllers.

Default company policies (Attendances settings):

| Situation | Default |
| --- | --- |
| Missing GPS on a personal device | Reject |
| GPS accuracy worse than the workplace limit | Needs review |
| Outside the allowed radius | Needs review |
| No workplace configured | Needs review |
| Punch photo with no detectable face | Needs review |
| Face too dark | Reject (recapture) |
| Face covered by a mask | Reject (recapture) |
| Mask classifier unavailable | Fail open (punch proceeds) |
| Face check library unavailable | Needs review |
| Kiosk without GPS | Allowed (device is assumed to be on site) |

Needs-review punches still create `hr.attendance` and appear under **Attendances → Exceptions & Audit**.

Punch photos on personal devices are checked server-side with OpenCV:

- **YuNet** detects one face and its landmarks.
- **Quality gate**: one face, minimum size, upright head, not turned.
- **Light gate**: median luminance of the face area must reach the configured minimum (default 45/255).
- **Mask gate**: a MobileNetV2 ONNX classifier scores the face; at or above the configured probability (default 0.80) the photo is rejected.
- **SFace** computes a 128-float embedding and compares it 1:1 with the employee's enrolled vector.

Cosine similarity bands: `>= 0.45` accepted, `0.30-0.45` Needs Review (punch recorded), `< 0.30` recapture. Dark photos and masked faces always recapture and do not create an `hr.attendance` row. Both gates can be turned off in Settings and their thresholds are configurable; the same gates run when HR enrolls a face, so a dark or masked selfie cannot become the stored template.

Mask classifier: `data/face_mask_mobilenetv2.onnx`, converted from `chandrikadeb7/Face-Mask-Detection` (MIT). See `data/LICENSES/face_mask_mobilenetv2.MIT.txt`. Punch-time capture still has no active liveness check; administrators can run the retrospective screen-replay review below.

## Admin screen-replay review (audit only, batch)

Only **Administrator** (`base.group_system`) can open **Attendances → Face Review**. A review scans stored punch photos from `hr.attendance.event.face_image` (rejected punches included by default) in date/company/employee/department/source/result scope:

- **YuNet 2023mar** detects faces and crops the only face for the liveness step.
- **MiniFASNetV2 2.7_80x80** (`face_antispoof_minifasnetv2.onnx`, Apache-2.0, SHA256 `0cbe5caec95c31de9d2ef845cb85407d76aecd1b6a2c0e343f7d35306bfbccb8`) classifies the crop as paper / live / screen in 2D. It is a passive single-image check, not a 3D/depth check.
- Outcomes: `live`, `screen_replay_suspected`, `print_suspected`, `uncertain`, plus face outcomes `single_face`, `no_face`, `multiple_faces`, `unreadable`, `no_photo`, `error`.
- Results are stored in `hr.attendance.face.review.batch` / `.line`; the punch and attendance rows are never changed and no photo copy is stored.
- A cron processes one small chunk per minute, serialized by an advisory lock, skips 15:45–17:15 ICT, and resumes from `last_event_id`. A second active review is refused.
- Scores are admin-review signals only, not proof of fraud. No active liveness, video challenge, or 3D depth capture is implemented.

System parameters (technical, optional): `hr_attendance_face_review.chunk_size` (default 200), `hr_attendance_face_review.quiet_start` (default `15:45`), `hr_attendance_face_review.quiet_end` (default `17:15`); set quiet values empty to disable the pause.

## Shared kiosk

Use the existing company kiosk URL. Enable **Employee PIN Identification** in Attendances settings. This addon intercepts barcode and manual kiosk punches so they:

- verify PIN with the hashed verifier
- take an advisory lock per employee
- write an audit event
- revoke the kiosk session after the punch so the next person cannot reuse it

## Rate limits

Failed PIN attempts are counted per employee code (hashed) and per IP. After the configured threshold the employee or IP is locked **temporarily** (1 / 5 / 15 minutes). Unauthenticated requests cannot permanently disable check-in.

## Scripted-client detection (audit only)

Personal-web punches are classified silently and stored on the audit event and
the attendance session:

- **Browser / In-app webview** (Zalo, Facebook, Messenger, Android/iOS webview) — normal.
- **Unknown** — a plausible client without navigation headers; visible but not flagged.
- **Scripted / direct API** — a non-browser user agent, or a generic client with no
  Origin/Referer/Fetch metadata.

A scripted classification sets **Suspected Script** on the event and **Suspected
Scripted Punch** on the attendance. The employee's response is unchanged (same
result, no extra fields), so detection is silent. HR can filter and group by it
under **Exceptions & Audit** and on the attendance list.

This is a heuristic, not proof: replayed browser headers look identical to the
portal. Detection never changes the punch result.

## HR screens

- Attendances → **Exceptions & Audit**
- Attendances → **Workplaces**
- Attendances → **Kiosk Devices**
- Attendance form: workplace, GPS accuracy, review status, event history
- Settings → Attendances → **Attendance Portal**

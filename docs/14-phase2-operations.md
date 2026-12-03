# Phase 2 operations: availability, completion reports, voice and analytics

This document describes the Phase 2 operational features and, just as
importantly, the deliberate boundaries that keep the system honest.

## Concepts kept separate

| Concept | Stored as | Never conflated with |
|---|---|---|
| Account enabled | `drivers.active` | Declared availability |
| Declared availability | `drivers.availability_status` + `driver_availability_events` | Physical location |
| Last-known location | `drivers.last_location_lat/lng/at` (nullable = unknown) | Declared availability |
| Booking lifecycle | `bookings.status` | Dispatch-offer lifecycle |
| Dispatch offer outcome | `dispatch_offers.status` (`PENDING`/`ACCEPTED`/`REJECTED`/`EXPIRED`) | Booking status |
| Service completion | `service_reports` + `service_report_lines` | Customer confirmation |
| Report review | `service_reports.status` (`SUBMITTED`/`REVIEWED`) | Report corrections |

An offer that expires is not a driver rejection: the booking returns to
`PENDING_DISPATCH` and the offer is marked `EXPIRED`.

## Driver availability

- Driver endpoint: `POST /api/driver/availability` with
  `{"status": "AVAILABLE|BUSY|UNAVAILABLE|OFF_SHIFT", "note": "optional"}`.
- Drivers cannot self-suspend; `SUSPENDED` is admin-only
  (`POST /api/admin/drivers/{id}/availability`).
- Every change appends to `driver_availability_events` with the previous status,
  actor and note, so history is never rewritten.
- A driver with a confirmed upcoming job cannot switch to `UNAVAILABLE` or
  `OFF_SHIFT`; they must ask the Oasis team to reassign first. This prevents a
  confirmed customer from being silently abandoned.
- Completing a job while `BUSY` returns the driver to `AVAILABLE`.

## Service-completion reports

A report is the record of what was actually served. Submitting one is the only
way a driver marks a booking `COMPLETED`.

- `POST /api/driver/bookings/{booking_id}/report`
  ```json
  {
    "confirm": true,
    "lines": [{"label": "vanilla", "quantity": 85, "unit": "cups"}],
    "notes": "Busy but smooth.",
    "exception_note": "",
    "voice_transcript": "optional raw transcript"
  }
  ```
- Validation: at least one line, at most 20; quantity must be a positive number
  up to 100,000; unit must be one of `cups`, `cones`, `scoops`, `servings`,
  `litres`, `kg`. Units are never mixed or converted.
- `confirm: true` is required. The UI shows a summary and the driver confirms.
- Only the assigned driver can submit; duplicate reports are refused by both a
  check and a database uniqueness constraint.
- Corrections: `POST /api/driver/bookings/{booking_id}/report/correct` requires
  a reason. Previous and new snapshots are written to
  `service_report_corrections`, the version increments, and a booking event is
  recorded. Reviewed reports are admin-only to correct.
- Admin review: `POST /api/admin/reports/{report_id}/review`.
- The driver portal only offers the report form for `CONFIRMED` jobs, so a
  report cannot mark an unassigned or cancelled booking complete.

## Voice-assisted reporting

Voice is an input method, never an authority.

1. The browser either uses on-device `SpeechRecognition` (text only, no audio
   leaves the device) or records audio and posts it to
   `POST /api/driver/transcribe`.
2. `TRANSCRIPTION_PROVIDER=mock` works offline. It returns only an explicit
   operator/test hint; it does not fabricate speech.
3. With `TRANSCRIPTION_PROVIDER=openai_compatible` and
   `TRANSCRIPTION_API_KEY`, audio goes to the configured OpenAI-compatible
   `/audio/transcriptions` endpoint.
4. The deterministic parser proposes quantity/unit lines and warns when it finds
   none. Nothing is persisted until the driver reviews and submits.
5. If transcription is disabled or unconfigured, the endpoint returns `503`
   with an honest "please type the report" message.

Supported upload types: webm, ogg, wav, mp3, mp4, m4a. Uploads are size-capped
by `TRANSCRIPTION_MAX_BYTES` (default 8 MB).

## Analytics and the control tower

All figures come from stored records; none are estimates.

- `GET /api/admin/dispatch` — existing counters plus `drivers_available`,
  `drivers_busy`, `unassigned`, `awaiting_driver`, `awaiting_customer`,
  `upcoming`, `active_services_today`, `missing_reports`,
  `reports_awaiting_review`, `rejected_offers`, `expired_offers`.
- `GET /api/admin/dispatch/assignments` — the control-tower table: every job
  with its report status and an explicit `next_action`
  (e.g. "Assign an eligible driver", "Completion report missing",
  "Review completion report").
- `GET /api/admin/analytics/drivers?date_from=&date_to=` — offers, accepted,
  rejected, expired, pending, decided, acceptance/rejection/response rates,
  average response seconds, completed services, reports submitted/reviewed/
  missing, report rate, and `small_sample` when fewer than five decisions exist.
  Rates with a zero denominator are `null`, not `0%`.
- `GET /api/admin/analytics/zones` — requests, completed, cancelled,
  unassigned, upcoming, rejected offers, and drivers covering vs available.
  Coverage uses the driver's assigned `service_areas`, not a guessed location.
- `GET /api/admin/analytics/consumption` — totals by unit, by driver and by
  zone, plus report status counts.
- CSV: `GET /api/admin/exports/drivers.csv`,
  `/exports/reports.csv`, `/exports/consumption.csv`. Cells beginning with
  `=`, `+`, `-`, `@` are prefixed with `'` to prevent spreadsheet formula
  injection.

Date filters are `YYYY-MM-DD`, inclusive, interpreted in UTC.

## Admin and driver UI

- `/driver` → availability selector, confirmed jobs with a **Report service**
  button, voice/text report form with editable lines, and a report status badge.
- `/admin` → **Operations** tab with the control tower, report review queue
  (including missing reports), driver performance, zone demand and consumption.
  The **Drivers** tab now shows declared availability and a per-driver
  availability selector. The **Customers** tab is a Customer 360 view:
  profile, lifetime counts, booking history, conversations and consent records.

## Limitations

- Voice transcription quality depends on the configured provider; the mock
  provider is for development and tests only.
- Analytics are computed on request from SQLite/PostgreSQL. At high volume a
  materialised reporting table or queue is recommended.
- Reports record what the driver states; they are not an independent inventory
  count. Review is a human control, not an audit of physical stock.
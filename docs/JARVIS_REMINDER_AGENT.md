# Jarvis Reminder Agent

Jarvis is the RajOS reminder agent. It turns your RajOS tasks into reminders
that the Android companion app delivers with local notifications and local
TextToSpeech. It uses no SMS gateway, no phone-call provider, and no paid
service.

---

## 1. What Jarvis does

- Watches your tasks and their due dates.
- Creates and updates reminders in the backend database.
- Syncs reminders and preferences to the Android app with your login token.
- Delivers reminders with Android `AlarmManager` and `NotificationManager`.
- Speaks reminders with the phone's built-in `TextToSpeech` engine when voice is on.
- Respects quiet hours and your saved preferences.
- Restores pending alarms after a phone reboot or an app update.
- Handles Snooze, Done, and Dismiss actions.

---

## 2. Architecture

```
Backend (FastAPI, SQLite)                 Android companion app
------------------------                  ---------------------------------
Tasks (POST/PATCH/DELETE)   ──JWT──▶      GET /v2/assistant/sync
  └─ reminder hooks                       SharedPreferences store (JSON)
Reminder engine                           AlarmManager (stable reminder IDs)
ReminderPreference (per user)             NotificationReceiver (alarm + actions)
GET /v2/assistant/sync        ◀──JWT──    Notification + optional TextToSpeech
```

### Backend files

| File | Purpose |
|------|---------|
| `backend/app/models/reminder.py` | `Reminder` model (`kind` recurrence column, `frequency` alias), statuses, relationships |
| `backend/app/models/reminder_preference.py` | `ReminderPreference` per-user settings |
| `backend/app/services/reminder_engine.py` | CRUD, ownership checks, task hooks, recurrence, preferences, due-reminder processing |
| `backend/app/services/reminder_writer.py` | Optional LLM wording with deterministic fallback |
| `backend/app/services/personal_assistant.py` | Jarvis service using the existing five agents |
| `backend/app/routers/assistant_v2.py` | Reminder, preference, sync, briefing, voice, device endpoints |
| `backend/app/routers/tasks.py` | Calls reminder hooks on task create/update/complete/toggle/delete |
| `backend/alembic/versions/b7e4c2a91f30_add_reminders_and_preferences.py` | Safe migration for reminders + preferences + push columns |

Database tables:

- `reminders`: `user_id`, optional `task_id`, `kind` (`once`, `daily`, `weekly`, `monthly`, `yearly`, `custom`), `trigger_time` (UTC), `status`, `message`, repeat fields, delivery tracking.
- `reminder_preferences`: one row per user with switches, times, lead time, quiet hours, max attempts, repeat interval, timezone, `last_sync_at`.

### Android files

| File | Purpose |
|------|---------|
| `network/ReminderStore.kt` | Persistent SharedPreferences/JSON store for reminders, settings, delivered occurrences, last sync |
| `network/ReminderSyncRepository.kt` | Authenticated `GET /v2/assistant/sync`, action calls, preference updates |
| `network/LocalNotificationService.kt` | Channels, AlarmManager scheduling, notifications, `VoiceAnnouncer` |
| `network/NotificationReceiver.kt` | Alarm trigger, Snooze 10m, Done, Dismiss, quiet hours, duplicate prevention |
| `firebase/SyncService.kt` | Background sync worker (`JobIntentService`) |
| `firebase/SyncReceiver.kt` | Boot/update/time-change recovery from persistent storage |
| `MainActivity.kt` / `ui/MainScreen.kt` | Login, sync, permissions, reminder list and persistent switches |

---

## 3. API endpoints

All `/v2/assistant/*` endpoints require a valid JWT access token
(`Authorization: Bearer <token>`). A missing or invalid token returns `401`.
Every reminder or task action checks that it belongs to the signed-in user;
another user's resource returns `404`.

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/v2/assistant/reminders` | List the user's reminders (`status`, `task_id`, `limit`) |
| `POST` | `/v2/assistant/reminders` | Create a reminder (`message`, `trigger_time` or `trigger_offset`, optional `task_id`, `kind`, repeat fields, `use_ai`) |
| `POST` | `/v2/assistant/reminders/set` | Same as above (compatibility alias) |
| `GET` | `/v2/assistant/reminders/upcoming` | Active reminders with `trigger_time >= now` (`hours`, `limit`) |
| `GET` | `/v2/assistant/reminders/overdue` | Active reminders whose time has passed |
| `GET` | `/v2/assistant/reminders/history` | Sent / delivered / acknowledged / dismissed / cancelled / failed reminders |
| `GET` | `/v2/assistant/reminders/{id}` | Reminder details |
| `PATCH`/`PUT` | `/v2/assistant/reminders/{id}` | Update message, trigger time, kind, repeat fields, quiet hours, status |
| `DELETE` | `/v2/assistant/reminders/{id}` | Delete a reminder |
| `POST` | `/v2/assistant/reminders/{id}/snooze` | Snooze (`snooze_minutes`, 1–1440) |
| `POST` | `/v2/assistant/reminders/{id}/acknowledge` | Mark acknowledged |
| `POST` | `/v2/assistant/reminders/{id}/dismiss` | Mark dismissed |
| `POST` | `/v2/assistant/reminders/complete-task/{task_id}` | Cancel active reminders for a task |
| `POST` | `/v2/assistant/reminders/task/{task_id}/reschedule` | Cancel and recreate reminders from the task deadline |
| `POST` | `/v2/assistant/tasks/{task_id}/deadline` | Change a task deadline and reschedule its reminders |
| `POST` | `/v2/assistant/reminders/wording` | Generate reminder wording for a task (`task_id`, `use_ai`) |
| `GET`/`PUT`/`PATCH` | `/v2/assistant/preferences` | Read or save reminder preferences |
| `POST` | `/v2/assistant/preferences/reset` | Reset preferences to safe defaults |
| `GET` | `/v2/assistant/sync` | Android sync: server time, open tasks, active reminders, preferences; also backfills missing task reminders and sets `last_sync_at` |
| `POST` | `/v2/assistant/briefing` | Daily briefing from real tasks |
| `POST`/`GET` | `/v2/assistant/voice/settings`, `/voice/status` | Persistent voice on/off |
| `GET` | `/v2/assistant/notifications/summary` | Real counts, next reminder, last sync |
| `GET` | `/v2/assistant/status` | Agent status |
| `POST` | `/v2/assistant/devices/register` / `unregister` / `check` | FCM/device registration |

Existing task APIs (`/tasks/*`), authentication, notes, memory, chat, search,
dashboard, FCM token registration, and the five agents are unchanged in
behaviour. Task create/update/complete/toggle/delete now also update reminders:

- Create with a due date: creates a reminder at `due - lead_time_minutes`.
- Complete: cancels active reminders for the task.
- Reopen: recalculates a reminder.
- Deadline change: shifts linked reminder times by the same difference.
- Deadline removed: cancels active reminders.
- Delete: detaches and cancels reminders so history can be kept.
- Priority is used to mark urgent reminders in sync responses.

---

## 4. Recurrence

- `kind` values: `once`, `daily`, `weekly`, `monthly`, `yearly`, `custom`.
- `kind="custom"` uses `interval_count` + `interval_unit`.
- Recurrence is calculated in the user's IANA timezone (`preferences.timezone`), so a daily 09:00 reminder stays at 09:00 local time across daylight-saving changes.
- Monthly/yearly days are clamped to the month length (for example Jan 31 + 1 month = Feb 28 in a non-leap year).
- When a recurring reminder is delivered, its `trigger_time` advances to the next future occurrence. Missed occurrences are skipped.
- A delivered occurrence is not delivered again (tracked with `trigger_time` / `last_delivered_at` on the backend and delivered-occurrence keys on Android).
- Recurrence stops when the reminder or linked task is completed, dismissed, cancelled, or when `recurring_reminders` is off.

---

## 5. Quiet hours and preferences

Preferences are stored per user in `reminder_preferences`:

| Setting | Default |
|---------|---------|
| Jarvis master switch | On |
| Task notifications | On |
| Voice reminders | On |
| Daily briefing | On |
| Overdue reminders | On |
| Upcoming deadline alerts | On |
| Recurring reminders | On |
| Morning briefing time | 09:00 |
| Evening summary time | 18:00 |
| Reminder lead time | 30 minutes |
| Quiet hours | 22:00–06:00 |
| Max reminder attempts | 3 |
| Repeat interval after failure | 10 minutes |
| Timezone | UTC |

Backend validation rejects invalid `HH:MM` values, out-of-range numbers, and
unknown timezone names. New users get defaults safely. Existing users keep
their other data and receive default reminder preferences. Settings are saved
in the database and returned by `/v2/assistant/sync` so the phone and web app
stay consistent.

Quiet hours behaviour on Android:

- Non-urgent reminders that fire during quiet hours are postponed to the end of quiet hours.
- Urgent/overdue reminders still appear on the urgent channel.
- Voice announcements are skipped during quiet hours.

Reminder sync and action behaviour:

- Acknowledged or dismissed task reminders are not recreated by sync/backfill.
  Changing the task deadline after that creates a fresh reminder.
- Android **Dismiss** calls the backend dismiss endpoint; **Done** acknowledges;
  **Snooze** moves the same reminder forward.
- Sync cancels only the alarm for an already-delivered occurrence. A visible
  notification stays until the user acts on it or completes the task.
- Task completion cancels active reminders; deleting a task detaches and cancels
  them so reminder history remains available.

---

## 6. Voice reminders (local TextToSpeech)

- Android uses `android.speech.tts.TextToSpeech` in `VoiceAnnouncer`.
- The voice switch is saved in `reminder_preferences.voice_reminders` and mirrored in the local store.
- `NotificationReceiver` checks the saved switch before speaking; voice is silent when off.
- Missing/unavailable TTS engines fail safely and never block the notification.
  `VoiceAnnouncer` catches TTS creation/config/speak errors and logs a warning.
- `stop()` and `shutdown()` are provided; overlapping speech uses `QUEUE_FLUSH`.
- No microphone permission is needed, no audio leaves the phone, and no call is placed.
- If Gemini/OpenAI is unavailable, backend wording falls back to a deterministic local template. Reminder delivery never depends on the LLM.
- Only the task title and due time are sent to the LLM when wording generation is requested.

### LLM wording (Gemini)

Configuration in `backend/.env`:

| Variable | Default | Notes |
|----------|---------|-------|
| `DEFAULT_LLM_PROVIDER` | `local` | Set `gemini` to use Gemini wording |
| `GEMINI_API_KEY` | empty | Never commit or log the key |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | `gemini-2.5-flash` returned 404 "no longer available to new users" during verification |
| `GEMINI_TIMEOUT_SECONDS` | `30` | Timeout falls back to local wording |

`ReminderMessageWriter` accepts only one clean message string from the LLM. It
rejects error flags, error markers, empty/newline/malformed output, JSON, and
over-long text, then uses the local template. The LLM cannot change task
deadlines, completion, or reminder fields.

---

## 7. Database migration

Migration `b7e4c2a91f30` (after `c4e8a1f6b2d7`):

- Creates `reminders` and its indexes only if they are missing.
- Creates `reminder_preferences` if missing.
- Adds missing `push_subscriptions` device/FCM columns without touching existing data.
- Preserves an existing `reminders` table and its rows.
- Has a downgrade that drops the reminder tables/indexes.

Run from the repository root:

```bash
# Always set DATABASE_URL for an explicit database
DATABASE_URL=sqlite:///./rajos.db ./backend/venv/Scripts/python.exe -m alembic -c alembic.ini upgrade head
```

For tests, use an isolated database URL (never the real `rajos.db`):

```bash
DATABASE_URL=sqlite:///D:/RajOS/backend/_test.db ./backend/venv/Scripts/python.exe -m alembic -c alembic.ini upgrade head
```

`Base.metadata.create_all` in `backend/app/main.py` also creates missing tables at startup, after all models are imported.

To run the backend test suite (isolated temporary SQLite database):

```bash
cd backend
./venv/Scripts/python.exe -m pytest tests -q
```

---

## 8. Android permissions and setup

| Permission | Why |
|------------|-----|
| `INTERNET`, `ACCESS_NETWORK_STATE` | Sync tasks/reminders with the backend |
| `POST_NOTIFICATIONS` | Show reminders (Android 13+) |
| `USE_EXACT_ALARM` | Exact reminder timing; granted at install for reminder apps |
| `SCHEDULE_EXACT_ALARM` | Exact alarms on Android 12; app asks for "Alarms & reminders" access and falls back to inexact alarms when unavailable |
| `RECEIVE_BOOT_COMPLETED` | Restore pending alarms after reboot |
| `WAKE_LOCK`, `VIBRATE` | Deliver reminders reliably |
| `SEND_SMS` | Optional phone sign-in: the phone sends its own verification SMS from its SIM (no paid SMS provider is used) |

Build the debug APK with the Gradle Wrapper:

```bash
cd android-companion
# Windows (Git Bash): set JAVA_HOME to a JDK 17+ (Android Studio's jbr works)
export JAVA_HOME="/c/Program Files/Android/Android Studio/jbr"
sh gradle/wrapper/gradlew -p . :app:assembleDebug
```

Point the app at your backend at build time:

```bash
sh gradle/wrapper/gradlew -p . :app:assembleDebug -PrajosBackendUrl=http://192.168.1.20:8000
```

Default URL is `http://10.0.2.2:8000` (emulator host loopback). Do not put API
keys in the APK; the app uses your login JWT only.

To update an installed debug app without losing login/reminder data:

```bash
adb install -r android-companion/app/build/outputs/apk/debug/app-debug.apk
```

---

## 9. Test a reminder

1. Start the backend and log in to the Android app.
2. Create a task with a due time two minutes ahead (web or app).
3. Open the app and tap **Sync Reminders**.
4. Lock the phone.
5. The reminder should appear on time with **Snooze 10m** and **Done**.
6. If voice is on, the reminder is spoken by the phone.
7. Tap **Done** or complete the task; the reminder is cancelled on the next sync.
8. Change the task deadline; the reminder moves to the new lead time after sync.
9. Restart the phone; pending alarms are restored from local storage after
   `BOOT_COMPLETED`.
10. Turn off internet; existing local alarms still fire. Turn the network back
    on and sync; the visible notification must stay until you act on it.

If the phone has no TextToSpeech engine, the notification still appears and a
`VoiceAnnouncer` warning is logged; real speech needs a device with an installed
TTS engine and a supported language. If a physical phone is not available,
physical-device behaviour (including real speech) remains UNTESTED.

---

## 10. Troubleshooting

| Issue | What to check |
|-------|---------------|
| No notification | `POST_NOTIFICATIONS` allowed; phone not in silent mode; battery optimisation off for RajOS |
| Late reminder | Allow **Alarms & reminders** for RajOS; Android may delay inexact alarms |
| No voice | TextToSpeech engine installed and language supported; voice switch on; not in quiet hours; media volume up |
| Reminders missing after login | Tap **Sync Reminders**; user must be signed in with the same account that owns the tasks |
| Reminder not cancelled after Done | Backend acknowledge is retried on next sync when online; local notification is removed immediately |
| Reboot recovery | `RECEIVE_BOOT_COMPLETED` granted, app opened at least once after install, local store has reminders |
| Backend reminder API returns 401 | Send a valid JWT in `Authorization: Bearer <token>` |
| Migration error | Use a writable `DATABASE_URL`; do not point tests at `rajos.db` |

---

## 11. Security and privacy

- All reminder/preference/sync endpoints require a valid JWT.
- Every action checks user ownership; cross-user access returns `404`.
- No API keys are stored in the Android app or frontend source.
- No sensitive tokens are logged.
- Reminder delivery is local; no SMS or phone calls are placed.
- Jarvis never changes deadlines or completes tasks without explicit user action.


---

## 12. Phase 1 verification (2026-12-23)

All tests below used isolated temporary databases/users. The real `rajos.db`
and user data were not changed.

| Area | Result | Evidence |
|------|--------|----------|
| Backend tests | PASS | `30 passed` (`pytest tests -q`), includes ownership/404 isolation, task field guard, sync no-resurrect, timeout/config/malformed-output tests |
| Real Gemini wording | PASS | Real authenticated call returned `"Please remember to submit your passport renewal form today."`; `ReminderMessageWriter` returned source `gemini`, message `"Just a friendly reminder to submit your passport renewal form by December 23, 2026."` (~4.19s). Network was intermittent; some 504/timeouts fell back to local wording. Timeout `0.001s` and missing key both fell back locally. Key was never printed or committed. |
| Browser E2E (headless Chrome) | PASS | Real login, task creation in Tasks UI, Jarvis panel shows upcoming/overdue reminders, all 8 switches toggle and persist, all timing fields save and survive reload, reset confirmation restores defaults, Snooze/Acknowledge/Dismiss update backend status and history. No console/page errors; only `404 /favicon.ico`. |
| Mobile layout | PASS | At 390x844 the sidebar is off-canvas, opens as a drawer with backdrop, and closes correctly; settings tabs scroll horizontally; `scrollWidth` = 390. Desktop 1440px layout checked with no overflow; drawer button hidden and sidebar visible. |
| Android emulator E2E | PASS (emulator) | Pixel_7 Android 15 AOSP, isolated test backend. Verified login/sync, exact alarm and notification on time with Snooze 10m/Done, Snooze updates alarm+backend, Done acknowledges, Dismiss marks dismissed, deadline change shifts reminder, task completion cancels it, quiet hours postpone until quiet end, offline delivery and recovery sync keeps a single visible notification. |
| Reboot recovery | PASS (emulator cold boot) | After emulator shutdown and cold boot, `SyncReceiver` received `BOOT_COMPLETED`, restored the alarm from local storage, and delivered the notification. `adb reboot` itself caused the emulator process to exit, so a full cold boot was used; physical-device reboot is UNTESTED. |
| Android voice (missing engine) | PASS (graceful path) | On the AOSP emulator (no TTS package), voice-enabled reminder still delivered and logged `VoiceAnnouncer: TextToSpeech not available on this device`. Real speech, overlapping speech stop, and unsupported-language behavior are UNTESTED because no installed TTS engine or physical device was available. |
| Frontend checks | PASS | `npx tsc --noEmit` and `npm run build` succeed. |
| Android build | PASS | `:app:assembleDebug --offline` succeeds. |
| Physical device | UNTESTED | No physical Android device was connected. |

Known limits and untested items:

- No physical Android device was available; real TTS speech, battery optimization,
  OEM background restrictions, and notification permission denial were not tested
  end to end.
- The emulator images available (Android 15 AOSP and API 37 Play Store) had no
  TextToSpeech engine package, so only the missing-engine graceful path was tested.
- Browser verification used headless Chrome against the local dev server; it did
  not test other browsers.

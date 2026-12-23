# OnePlus + RajOS Jarvis — Phone Setup Guide

This guide shows how to install the RajOS Android app on your phone and set it
up to deliver reminders as local notifications and voice announcements.

RajOS does not use SMS gateways or calling services. It does not need credits,
phone numbers, or paid accounts. Reminders are delivered by the phone itself.

For how the reminder agent works, see
[JARVIS_REMINDER_AGENT.md](JARVIS_REMINDER_AGENT.md).

---

## 1. Prerequisites

| Item | Description |
|------|-------------|
| **Android phone** | Android 7.0 (API 24) or newer. OxygenOS 13+ recommended. |
| **Laptop** | Runs the RajOS backend (Python/FastAPI). |
| **RajOS APK** | Debug APK built from this repository. |
| **Network** | Phone and laptop on the same Wi-Fi. |
| **Text-to-speech engine** | Most phones have one (for example Google Speech Services). It is needed for voice announcements only. |

---

## 2. Build the APK

The APK is built from the `android-companion` folder.

### Option A: Android Studio (recommended)
1. Open the `android-companion` folder in Android Studio.
2. Wait for the Gradle sync to finish.
3. Select **Build → Build App Bundle(s) / APK(s) → Build APK(s)**.
4. Find the APK at `android-companion/app/build/outputs/apk/debug/app-debug.apk`.

### Option B: Command line
From the `android-companion` folder:

```bash
java -cp gradle/wrapper/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain :app:assembleDebug
```

Set `JAVA_HOME` to a JDK 17 if the command fails.

To point the app at your laptop, pass the backend URL when you build:

```bash
java -cp gradle/wrapper/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain \
  :app:assembleDebug -PrajosBackendUrl=http://192.168.1.20:8000
```

Use your laptop's LAN IP address. The default `http://10.0.2.2:8000` works only
in the Android emulator.

---

## 3. Install the APK

1. Copy `app-debug.apk` to the phone (USB, email, or cloud storage).
2. On the phone, open the file.
3. If Android blocks the install, allow **Install unknown apps** for the app you
   used to open the file (**Settings → Security → Install unknown apps**).
4. Tap **Install**, then **Open**.

---

## 4. Start the backend

On the laptop, from the `backend` folder:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

`--host 0.0.0.0` lets the phone reach the laptop on the local network.

Check that the API works: open `http://<laptop-ip>:8000/health` in a browser.

---

## 5. Log in

1. Open the RajOS app.
2. Tap **Login** and enter your email and password, or tap **Register** to make
   an account.
3. When the login succeeds, the app shows your connected account.

---

## 6. Allow permissions

### 6.1 Notifications (Android 13+)
1. The app asks **"Allow RajOS to post notifications?"**. Tap **Allow**.
2. If you missed it: **Settings → Apps → RajOS → Notifications → Allow notifications**.

### 6.2 Alarms and reminders
The app declares the `USE_EXACT_ALARM` permission for reminder apps. Android
grants it at install, so reminders fire on time.

If reminders arrive late, check **Settings → Apps → RajOS → Alarms & reminders**
and allow it. Some OxygenOS versions hide this under **Special app access**.

### 6.3 Battery
1. Go to **Settings → Battery → Battery optimization**.
2. Find **RajOS** and choose **Don't optimize**.
3. On OnePlus: **Settings → Battery → Auto start** and allow RajOS.

### 6.4 Text-to-speech (voice only)
No microphone permission is needed. Voice announcements use the phone's
Text-to-speech engine. Check that an engine is installed:
**Settings → Accessibility → Text-to-speech output**.

---

## 7. Notification channels

The app creates three channels on first use:

| Channel ID | Name | Use |
|------------|------|-----|
| `rajos_reminder_channel` | RajOS Reminders | Normal reminders |
| `rajos_quiet_channel` | RajOS Quiet Hours | Low-priority reminders |
| `rajos_urgent_channel` | RajOS Urgent | Urgent and overdue tasks |

Long-press a RajOS notification and tap the gear icon to change its channel
settings.

---

## 8. Jarvis reminder settings

In the web app, open **Settings → Jarvis Reminder Agent**. From there you can:

- Turn the agent on or off.
- Turn task notifications, voice reminders, daily summary, overdue reminders,
  upcoming deadline alerts, and recurring task reminders on or off.
- Set the morning and evening summary times, default lead time, quiet hours,
  and the maximum number of reminder attempts.

The panel loads and saves your settings in the backend database. The Android
app receives the same settings when it syncs.

Voice announcements speak the reminder title and message, for example:
*"RajOS reminder test. Drink water and stretch."*

---

## 9. Test a reminder

1. In RajOS, create a task that is due in two minutes.
2. Lock the phone and wait.
3. Tap **Sync Reminders** in the app. Then lock the phone.
4. At the due time you should get a notification with two buttons:
   **Snooze 10m** and **Done**.
5. If voice is on, you should hear the reminder.

**Snooze 10m** schedules the reminder again after 10 minutes.
**Done** removes the notification and cancels the reminder. **Dismiss** removes the notification only.

---

## 10. Troubleshooting

| Issue | What to check |
|-------|---------------|
| No notification | POST_NOTIFICATIONS is allowed. The phone is not in silent mode. Battery optimization is off for RajOS. |
| Notification is late | Allow **Alarms & reminders** for RajOS. Check auto-start and background activity settings. |
| No sound | The phone is not in silent mode. The notification channel is not muted. |
| No voice | A text-to-speech engine is installed and set. Media volume is up. |
| Reminders after a restart | Pending alarms are restored from local storage on boot. Open the app once after install so the boot receiver can run. |
| App cannot reach the backend | Phone and laptop are on the same Wi-Fi. The backend runs with `--host 0.0.0.0`. The APK was built with your laptop's IP. |
| APK will not install | Allow install from unknown apps. Android 7.0 (API 24) or newer is required. |

---

## 11. Quick reference

| Setting | Where | Default |
|---------|-------|---------|
| Quiet hours | RajOS → Settings → Jarvis Reminder Agent | 22:00–06:00 |
| Voice announcements | RajOS → Settings → Jarvis Reminder Agent | On |
| Task notifications | RajOS → Settings → Jarvis Reminder Agent | On |
| Alarms & reminders | Android → Apps → RajOS → Alarms & reminders | Allowed |
| Notification channels | Android → Apps → RajOS → Notifications | 3 channels |

---

## 12. Privacy and cost

- Reminders are built on the phone with Android `AlarmManager` and shown with
  `NotificationManager`.
- Voice uses the phone's `TextToSpeech` engine. No audio leaves the device.
- No SMS is sent. No call is placed. No credits are used.
- The backend stores your tasks. The phone fetches them with your login token.

---

**RajOS V2 — Jarvis Android Companion**

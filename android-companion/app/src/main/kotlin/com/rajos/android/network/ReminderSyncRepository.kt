package com.rajos.android.network

import android.content.Context
import android.util.Log
import com.rajos.android.BuildConfig
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/** Result of one sync attempt. */
data class ReminderSyncResult(
    val success: Boolean,
    val reminderCount: Int = 0,
    val message: String = ""
)

/**
 * Fetches the authenticated user's reminders and preferences from the RajOS
 * backend, stores them locally and re-schedules local alarms.
 *
 * Network failures never remove local reminders or alarms.
 */
object ReminderSyncRepository {

    private const val TAG = "ReminderSync"
    private const val CONNECT_TIMEOUT_MS = 10_000
    private const val READ_TIMEOUT_MS = 15_000
    private const val PREFS_NAME = "rajos_auth"
    private const val KEY_EMAIL = "user_email"

    private val executor = Executors.newSingleThreadExecutor()

    fun syncAsync(context: Context, onDone: ((ReminderSyncResult) -> Unit)? = null) {
        val appContext = context.applicationContext
        executor.execute {
            val result = syncBlocking(appContext)
            if (onDone != null) {
                android.os.Handler(android.os.Looper.getMainLooper()).post { onDone(result) }
            }
        }
    }

    /** Must run on a worker thread. */
    fun syncBlocking(context: Context): ReminderSyncResult {
        val appContext = context.applicationContext
        val token = AuthRepository.currentAccessToken(appContext)
        if (token.isNullOrBlank()) {
            return ReminderSyncResult(false, message = "Not signed in")
        }
        return try {
            val payload = request(appContext, "GET", "/v2/assistant/sync", token, null)
                ?: return ReminderSyncResult(false, message = "Sync failed")

            // 1. Preferences
            val prefs = payload.optJSONObject("preferences")
            if (prefs != null) {
                ReminderStore.setBool(appContext, ReminderStore.KEY_MASTER_ENABLED, prefs.optBoolean("master_enabled", true))
                ReminderStore.setBool(appContext, ReminderStore.KEY_NOTIFICATIONS_ENABLED, prefs.optBoolean("task_notifications", true))
                ReminderStore.setBool(appContext, ReminderStore.KEY_VOICE_ENABLED, prefs.optBoolean("voice_reminders", true))
                ReminderStore.setBool(appContext, ReminderStore.KEY_DAILY_BRIEFING, prefs.optBoolean("daily_briefing", true))
                ReminderStore.setString(appContext, ReminderStore.KEY_QUIET_START, prefs.optString("quiet_hours_start", ""))
                ReminderStore.setString(appContext, ReminderStore.KEY_QUIET_END, prefs.optString("quiet_hours_end", ""))
                if (!ReminderStore.isVoiceEnabled(appContext)) {
                    VoiceAnnouncer.stop()
                }
            }

            // 2. Reminders (include task titles for the notification text)
            val taskTitles = HashMap<Int, String>()
            val tasks = payload.optJSONArray("tasks")
            if (tasks != null) {
                for (i in 0 until tasks.length()) {
                    val t = tasks.optJSONObject(i) ?: continue
                    taskTitles[t.optInt("id")] = t.optString("title", "")
                }
            }

            val remindersArray = payload.optJSONArray("reminders") ?: JSONArray()
            val newReminders = ArrayList<StoredReminder>()
            for (i in 0 until remindersArray.length()) {
                val r = remindersArray.optJSONObject(i) ?: continue
                val id = r.optInt("id", 0)
                if (id <= 0) continue
                val triggerAt = ReminderTime.parseIsoToMillis(r.optString("trigger_time", null)) ?: continue
                val taskId: Int? = if (r.isNull("task_id")) null else r.optInt("task_id")
                val fallbackTitle = r.optString("task_title", "")
                val title: String = (if (taskId != null) taskTitles[taskId] else null)
                    ?.ifBlank { null }
                    ?: fallbackTitle.ifBlank { "RajOS Reminder" }
                newReminders.add(
                    StoredReminder(
                        id = id,
                        taskId = taskId,
                        title = title,
                        message = r.optString("message", "Reminder"),
                        triggerAt = triggerAt,
                        kind = r.optString("kind", "once"),
                        urgency = r.optString("urgency", "normal"),
                        overdue = r.optBoolean("overdue", false)
                    )
                )
            }

            val previous = ReminderStore.loadReminders(appContext)
            ReminderStore.saveReminders(appContext, newReminders)
            LocalNotificationService.applyReminderSet(appContext, previous, newReminders)
            ReminderStore.setLastSyncAt(appContext, System.currentTimeMillis())

            ReminderSyncResult(true, newReminders.size, "Synced ${newReminders.size} reminder(s)")
        } catch (e: Exception) {
            Log.w(TAG, "Reminder sync failed", e)
            // Keep the previous local reminders and alarms untouched.
            ReminderSyncResult(false, ReminderStore.loadReminders(appContext).size, e.message ?: "Sync failed")
        }
    }

    // ── Reminder actions (best-effort backend updates) ───────────────────────

    fun acknowledgeAsync(context: Context, reminderId: Int) {
        val appContext = context.applicationContext
        executor.execute {
            val token = AuthRepository.currentAccessToken(appContext) ?: return@execute
            request(appContext, "POST", "/v2/assistant/reminders/$reminderId/acknowledge", token, null)
            Log.d(TAG, "Reminder $reminderId acknowledged on backend")
        }
    }

    fun snoozeAsync(context: Context, reminderId: Int, minutes: Int) {
        val appContext = context.applicationContext
        executor.execute {
            val token = AuthRepository.currentAccessToken(appContext) ?: return@execute
            val body = JSONObject().put("snooze_minutes", minutes)
            request(appContext, "POST", "/v2/assistant/reminders/$reminderId/snooze", token, body)
            Log.d(TAG, "Reminder $reminderId snoozed for $minutes min on backend")
        }
    }

    fun dismissAsync(context: Context, reminderId: Int) {
        val appContext = context.applicationContext
        executor.execute {
            val token = AuthRepository.currentAccessToken(appContext) ?: return@execute
            request(appContext, "POST", "/v2/assistant/reminders/$reminderId/dismiss", token, null)
            Log.d(TAG, "Reminder $reminderId dismissed on backend")
        }
    }

    /** Push a local preference change (voice / notifications / quiet hours) to the backend. */
    fun updatePreferenceAsync(context: Context, patch: JSONObject, onResult: ((Boolean) -> Unit)? = null) {
        val appContext = context.applicationContext
        executor.execute {
            val token = AuthRepository.currentAccessToken(appContext)
            val ok = if (token.isNullOrBlank()) {
                false
            } else {
                request(appContext, "PUT", "/v2/assistant/preferences", token, patch) != null
            }
            if (onResult != null) {
                android.os.Handler(android.os.Looper.getMainLooper()).post { onResult(ok) }
            }
        }
    }

    private fun request(
        context: Context,
        method: String,
        path: String,
        token: String,
        body: JSONObject?
    ): JSONObject? {
        var connection: HttpURLConnection? = null
        try {
            connection = (URL(BuildConfig.BACKEND_BASE_URL + path).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                setRequestProperty("Accept", "application/json")
                setRequestProperty("Authorization", "Bearer $token")
                if (body != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                }
            }
            if (body != null) {
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val code = connection.responseCode
            val text = (if (code in 200..299) connection.inputStream else connection.errorStream)
                ?.bufferedReader()
                ?.use { it.readText() }
                .orEmpty()
            if (code !in 200..299) {
                if (code == HttpURLConnection.HTTP_UNAUTHORIZED) {
                    AuthRepository.notifySessionExpired(context)
                }
                Log.w(TAG, "$method $path failed (HTTP $code)")
                return null
            }
            return if (text.isBlank()) JSONObject() else JSONObject(text)
        } catch (e: Exception) {
            Log.w(TAG, "$method $path failed: ${e.message}")
            return null
        } finally {
            connection?.disconnect()
        }
    }
}

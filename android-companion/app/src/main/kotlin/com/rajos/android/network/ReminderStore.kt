package com.rajos.android.network

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/** One reminder synced from the RajOS backend and stored on the device. */
data class StoredReminder(
    val id: Int,
    val taskId: Int?,
    val title: String,
    val message: String,
    val triggerAt: Long,
    val kind: String,
    val urgency: String,
    val overdue: Boolean
) {
    fun toJson(): JSONObject = JSONObject()
        .put("id", id)
        .put("task_id", taskId ?: JSONObject.NULL)
        .put("title", title)
        .put("message", message)
        .put("trigger_at", triggerAt)
        .put("kind", kind)
        .put("urgency", urgency)
        .put("overdue", overdue)

    companion object {
        fun fromJson(obj: JSONObject): StoredReminder = StoredReminder(
            id = obj.optInt("id"),
            taskId = if (obj.isNull("task_id")) null else obj.optInt("task_id"),
            title = obj.optString("title", "RajOS Reminder"),
            message = obj.optString("message", ""),
            triggerAt = obj.optLong("trigger_at", 0L),
            kind = obj.optString("kind", "once"),
            urgency = obj.optString("urgency", "normal"),
            overdue = obj.optBoolean("overdue", false)
        )
    }
}

/** Helpers to parse the UTC ISO timestamps the backend sends. */
object ReminderTime {
    fun parseIsoToMillis(value: String?): Long? {
        if (value.isNullOrBlank()) return null
        return try {
            val trimmed = value.trim()
            // Backend timestamps are always UTC. We parse the date/time part as UTC
            // and add the fractional seconds separately so any precision works.
            val base = trimmed.substring(0, 19)
            val sdf = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).apply {
                timeZone = TimeZone.getTimeZone("UTC")
            }
            val millis = sdf.parse(base)?.time ?: return null
            var fraction = 0L
            val dot = trimmed.indexOf('.')
            if (dot in 19 until trimmed.length) {
                val digits = trimmed.substring(dot + 1).takeWhile { it.isDigit() }
                if (digits.isNotEmpty()) {
                    fraction = digits.padEnd(3, '0').take(3).toLongOrNull() ?: 0L
                }
            }
            val offsetMinutes = parseOffsetMinutes(trimmed)
            millis + fraction - offsetMinutes * 60_000L
        } catch (e: Exception) {
            null
        }
    }

    private fun parseOffsetMinutes(value: String): Long {
        if (value.endsWith("Z")) return 0L
        // Find +HH:MM or -HH:MM after the time part.
        val signIndex = value.lastIndexOfAny(charArrayOf('+', '-'))
        if (signIndex <= 10) return 0L
        val offset = value.substring(signIndex + 1)
        val parts = offset.split(':')
        if (parts.size < 2) return 0L
        val hours = parts[0].toLongOrNull() ?: return 0L
        val minutes = parts[1].take(2).toLongOrNull() ?: 0L
        val total = hours * 60 + minutes
        return if (value[signIndex] == '-') -total else total
    }

    fun formatLocal(millis: Long): String {
        if (millis <= 0L) return "—"
        return SimpleDateFormat("dd MMM yyyy, HH:mm", Locale.getDefault()).format(Date(millis))
    }
}

/**
 * Persistent local reminder storage (SharedPreferences + JSON).
 *
 * Stores the last synced reminders, synced preferences, delivered-occurrence
 * keys (duplicate prevention) and the last successful sync time so alarms can
 * be restored after a reboot or an app update.
 */
object ReminderStore {

    private const val PREFS = "rajos_reminder_store"
    private const val KEY_REMINDERS = "reminders"
    private const val KEY_DELIVERED = "delivered_occurrences"
    private const val KEY_LAST_SYNC = "last_sync_at"

    const val KEY_MASTER_ENABLED = "master_enabled"
    const val KEY_NOTIFICATIONS_ENABLED = "notifications_enabled"
    const val KEY_VOICE_ENABLED = "voice_enabled"
    const val KEY_QUIET_START = "quiet_start"
    const val KEY_QUIET_END = "quiet_end"
    const val KEY_DAILY_BRIEFING = "daily_briefing"

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun loadReminders(context: Context): List<StoredReminder> {
        val raw = prefs(context).getString(KEY_REMINDERS, null) ?: return emptyList()
        return try {
            val array = JSONArray(raw)
            val result = ArrayList<StoredReminder>(array.length())
            for (i in 0 until array.length()) {
                val obj = array.optJSONObject(i) ?: continue
                result.add(StoredReminder.fromJson(obj))
            }
            result
        } catch (e: Exception) {
            emptyList()
        }
    }

    fun saveReminders(context: Context, reminders: List<StoredReminder>) {
        val array = JSONArray()
        reminders.forEach { array.put(it.toJson()) }
        prefs(context).edit().putString(KEY_REMINDERS, array.toString()).apply()
    }

    fun lastSyncAt(context: Context): Long = prefs(context).getLong(KEY_LAST_SYNC, 0L)

    fun setLastSyncAt(context: Context, millis: Long) {
        prefs(context).edit().putLong(KEY_LAST_SYNC, millis).apply()
    }

    fun isOccurrenceDelivered(context: Context, reminderId: Int, triggerAt: Long): Boolean {
        return prefs(context).getStringSet(KEY_DELIVERED, emptySet())
            ?.contains("$reminderId:$triggerAt") == true
    }

    fun markOccurrenceDelivered(context: Context, reminderId: Int, triggerAt: Long) {
        val p = prefs(context)
        val current = HashSet(p.getStringSet(KEY_DELIVERED, emptySet()) ?: emptySet())
        current.add("$reminderId:$triggerAt")
        // Keep the set small; old occurrences are no longer scheduled.
        val trimmed = if (current.size > 300) {
            current.drop(current.size - 200).toSet()
        } else {
            current
        }
        p.edit().putStringSet(KEY_DELIVERED, trimmed).apply()
    }

    fun clearDeliveredFor(context: Context, reminderId: Int) {
        val p = prefs(context)
        val current = (p.getStringSet(KEY_DELIVERED, emptySet()) ?: emptySet())
            .filterNot { it.startsWith("$reminderId:") }
            .toSet()
        p.edit().putStringSet(KEY_DELIVERED, current).apply()
    }

    fun getBool(context: Context, key: String, default: Boolean): Boolean =
        prefs(context).getBoolean(key, default)

    fun setBool(context: Context, key: String, value: Boolean) {
        prefs(context).edit().putBoolean(key, value).apply()
    }

    fun getString(context: Context, key: String, default: String?): String? =
        prefs(context).getString(key, default)

    fun setString(context: Context, key: String, value: String?) {
        val editor = prefs(context).edit()
        if (value.isNullOrBlank()) editor.remove(key) else editor.putString(key, value)
        editor.apply()
    }

    fun isVoiceEnabled(context: Context): Boolean = getBool(context, KEY_VOICE_ENABLED, true)
    fun isNotificationsEnabled(context: Context): Boolean = getBool(context, KEY_NOTIFICATIONS_ENABLED, true)
    fun isMasterEnabled(context: Context): Boolean = getBool(context, KEY_MASTER_ENABLED, true)
    fun isDailyBriefingEnabled(context: Context): Boolean = getBool(context, KEY_DAILY_BRIEFING, true)

    /** True when the current local time is inside the stored quiet hours. */
    fun isInQuietHours(context: Context, nowMillis: Long = System.currentTimeMillis()): Boolean {
        val start = parseMinutes(getString(context, KEY_QUIET_START, null)) ?: return false
        val end = parseMinutes(getString(context, KEY_QUIET_END, null)) ?: return false
        if (start == end) return false
        val cal = java.util.Calendar.getInstance()
        cal.timeInMillis = nowMillis
        val nowMinutes = cal.get(java.util.Calendar.HOUR_OF_DAY) * 60 + cal.get(java.util.Calendar.MINUTE)
        return if (start < end) {
            nowMinutes in start until end
        } else {
            nowMinutes >= start || nowMinutes < end
        }
    }

    /** Milliseconds until the stored quiet hours end (or 0 when not in them). */
    fun millisUntilQuietHoursEnd(context: Context, nowMillis: Long = System.currentTimeMillis()): Long {
        if (!isInQuietHours(context, nowMillis)) return 0L
        val end = parseMinutes(getString(context, KEY_QUIET_END, null)) ?: return 0L
        val cal = java.util.Calendar.getInstance()
        cal.timeInMillis = nowMillis
        val nowMinutes = cal.get(java.util.Calendar.HOUR_OF_DAY) * 60 + cal.get(java.util.Calendar.MINUTE)
        var deltaMinutes = end - nowMinutes
        if (deltaMinutes <= 0) deltaMinutes += 24 * 60
        return deltaMinutes * 60_000L
    }

    private fun parseMinutes(value: String?): Int? {
        if (value.isNullOrBlank()) return null
        val parts = value.trim().split(':')
        if (parts.size < 2) return null
        val h = parts[0].toIntOrNull() ?: return null
        val m = parts[1].toIntOrNull() ?: return null
        if (h !in 0..23 || m !in 0..59) return null
        return h * 60 + m
    }
}

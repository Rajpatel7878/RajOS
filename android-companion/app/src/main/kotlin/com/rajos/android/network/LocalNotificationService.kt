package com.rajos.android.network

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.speech.tts.TextToSpeech
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.rajos.android.MainActivity
import com.rajos.android.R
import java.util.Locale

/**
 * Local Android reminder delivery.
 *
 * Uses only native Android features: NotificationManager, AlarmManager and
 * TextToSpeech. No SMS, no phone calls, no paid services.
 */
object LocalNotificationService {

    const val CHANNEL_DEFAULT = "rajos_reminder_channel"
    const val CHANNEL_QUIET = "rajos_quiet_channel"
    const val CHANNEL_URGENT = "rajos_urgent_channel"
    private const val TAG = "LocalNotification"

    enum class UrgencyLevel { NORMAL, URGENT, OVERDUE }

    fun urgencyFrom(value: String?): UrgencyLevel = when (value?.lowercase(Locale.US)) {
        "overdue" -> UrgencyLevel.OVERDUE
        "urgent", "high" -> UrgencyLevel.URGENT
        else -> UrgencyLevel.NORMAL
    }

    /** Create the notification channels. Safe to call more than once. */
    fun createNotificationChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return

        val defaultChannel = NotificationChannel(
            CHANNEL_DEFAULT,
            "RajOS Reminders",
            NotificationManager.IMPORTANCE_DEFAULT
        ).apply {
            description = "Local task reminders from your RajOS agent"
        }

        val quietChannel = NotificationChannel(
            CHANNEL_QUIET,
            "RajOS Quiet Hours",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "Low-priority reminders used during quiet hours"
        }

        val urgentChannel = NotificationChannel(
            CHANNEL_URGENT,
            "RajOS Urgent",
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = "Urgent and overdue task reminders"
            enableLights(true)
            enableVibration(true)
        }

        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannels(listOf(defaultChannel, quietChannel, urgentChannel))
    }

    private fun channelFor(urgency: UrgencyLevel, quiet: Boolean = false): String = when {
        quiet && urgency == UrgencyLevel.NORMAL -> CHANNEL_QUIET
        urgency == UrgencyLevel.URGENT || urgency == UrgencyLevel.OVERDUE -> CHANNEL_URGENT
        else -> CHANNEL_DEFAULT
    }

    private fun actionRequestCode(reminderId: Int, offset: Int): Int = reminderId * 10 + offset

    /** Show a reminder notification with snooze, done and dismiss actions. */
    fun showReminderNotification(
        context: Context,
        title: String,
        message: String,
        reminderId: Int = 1000,
        urgency: UrgencyLevel = UrgencyLevel.NORMAL,
        quiet: Boolean = false
    ) {
        createNotificationChannels(context)

        val contentIntent = PendingIntent.getActivity(
            context,
            reminderId,
            Intent(context, MainActivity::class.java).apply {
                putExtra("reminder_action", "view")
                putExtra("reminder_title", title)
                putExtra("reminder_id", reminderId)
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        fun actionIntent(action: String, offset: Int): PendingIntent =
            PendingIntent.getBroadcast(
                context,
                actionRequestCode(reminderId, offset),
                Intent(context, NotificationReceiver::class.java).apply {
                    this.action = action
                    putExtra(NotificationReceiver.EXTRA_REMINDER_ID, reminderId)
                    putExtra(NotificationReceiver.EXTRA_TITLE, title)
                    putExtra(NotificationReceiver.EXTRA_MESSAGE, message)
                    putExtra(NotificationReceiver.EXTRA_URGENCY, urgency.name)
                },
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )

        val builder = NotificationCompat.Builder(context, channelFor(urgency, quiet))
            .setSmallIcon(R.drawable.ic_notification_reminder)
            .setContentTitle(title)
            .setContentText(message)
            .setStyle(NotificationCompat.BigTextStyle().bigText(message))
            .setPriority(
                when (urgency) {
                    UrgencyLevel.URGENT, UrgencyLevel.OVERDUE -> NotificationCompat.PRIORITY_HIGH
                    else -> NotificationCompat.PRIORITY_DEFAULT
                }
            )
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
            .setContentIntent(contentIntent)
            .addAction(0, "Snooze 10m", actionIntent(NotificationReceiver.ACTION_SNOOZE_10M, 1))
            .addAction(0, "Done", actionIntent(NotificationReceiver.ACTION_COMPLETE, 2))
            .setDeleteIntent(actionIntent(NotificationReceiver.ACTION_DISMISS, 3))

        if (urgency == UrgencyLevel.URGENT || urgency == UrgencyLevel.OVERDUE) {
            builder.setDefaults(NotificationCompat.DEFAULT_ALL)
        }

        try {
            NotificationManagerCompat.from(context).notify(reminderId, builder.build())
        } catch (e: SecurityException) {
            // POST_NOTIFICATIONS not granted
            Log.w(TAG, "Notification permission missing: ${e.message}")
        }
    }

    /** Schedule a local reminder at a given time (epoch millis). */
    fun scheduleReminder(
        context: Context,
        triggerTime: Long,
        title: String,
        message: String,
        reminderId: Int,
        urgency: UrgencyLevel = UrgencyLevel.NORMAL
    ) {
        val alarmManager = context.getSystemService(AlarmManager::class.java)

        val pendingIntent = PendingIntent.getBroadcast(
            context,
            reminderId,
            Intent(context, NotificationReceiver::class.java).apply {
                action = NotificationReceiver.ACTION_TRIGGER
                putExtra(NotificationReceiver.EXTRA_REMINDER_ID, reminderId)
                putExtra(NotificationReceiver.EXTRA_TITLE, title)
                putExtra(NotificationReceiver.EXTRA_MESSAGE, message)
                putExtra(NotificationReceiver.EXTRA_URGENCY, urgency.name)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val canExact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            alarmManager.canScheduleExactAlarms()

        try {
            if (canExact) {
                alarmManager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerTime, pendingIntent)
            } else {
                // Inexact fallback when exact alarms are not allowed.
                alarmManager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerTime, pendingIntent)
            }
            Log.d(TAG, "Reminder $reminderId scheduled for $triggerTime (exact=$canExact)")
        } catch (e: SecurityException) {
            Log.w(TAG, "Exact alarm permission missing, falling back to inexact alarm: ${e.message}")
            alarmManager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerTime, pendingIntent)
        }
    }

    /** Cancel only the scheduled alarm, keeping any visible notification. */
    fun cancelAlarm(context: Context, reminderId: Int) {
        val alarmManager = context.getSystemService(AlarmManager::class.java)
        val pendingIntent = PendingIntent.getBroadcast(
            context,
            reminderId,
            Intent(context, NotificationReceiver::class.java).apply {
                action = NotificationReceiver.ACTION_TRIGGER
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        alarmManager.cancel(pendingIntent)
        pendingIntent.cancel()
        Log.d(TAG, "Reminder $reminderId alarm cancelled")
    }

    /** Cancel a scheduled reminder and remove its notification. */
    fun cancelReminder(context: Context, reminderId: Int) {
        cancelAlarm(context, reminderId)
        NotificationManagerCompat.from(context).cancel(reminderId)
        Log.d(TAG, "Reminder $reminderId cancelled")
    }

    /**
     * Apply a newly synced reminder set: cancel alarms for removed/changed
     * reminders and schedule the active ones. Stable reminder IDs prevent
     * duplicate alarms (the same PendingIntent request code is replaced).
     */
    fun applyReminderSet(
        context: Context,
        previous: List<StoredReminder>,
        current: List<StoredReminder>
    ) {
        val newIds = current.map { it.id }.toSet()
        previous.filter { it.id !in newIds }.forEach { removed ->
            cancelReminder(context, removed.id)
            ReminderStore.clearDeliveredFor(context, removed.id)
        }

        if (!ReminderStore.isMasterEnabled(context) || !ReminderStore.isNotificationsEnabled(context)) {
            current.forEach { cancelReminder(context, it.id) }
            return
        }

        current.forEach { reminder ->
            if (ReminderStore.isOccurrenceDelivered(context, reminder.id, reminder.triggerAt)) {
                // This occurrence was already delivered; stop the alarm only.
                // Keep the visible notification until the user handles it.
                cancelAlarm(context, reminder.id)
                return@forEach
            }
            scheduleReminder(
                context,
                triggerTime = reminder.triggerAt,
                title = reminder.title,
                message = reminder.message,
                reminderId = reminder.id,
                urgency = urgencyFrom(reminder.urgency)
            )
        }
    }

    /** Restore all pending alarms from persistent storage (after reboot/update). */
    fun rescheduleAllFromStore(context: Context) {
        createNotificationChannels(context)
        if (!ReminderStore.isMasterEnabled(context) || !ReminderStore.isNotificationsEnabled(context)) {
            return
        }
        val reminders = ReminderStore.loadReminders(context)
        reminders.forEach { reminder ->
            if (ReminderStore.isOccurrenceDelivered(context, reminder.id, reminder.triggerAt)) {
                return@forEach
            }
            scheduleReminder(
                context,
                triggerTime = reminder.triggerAt,
                title = reminder.title,
                message = reminder.message,
                reminderId = reminder.id,
                urgency = urgencyFrom(reminder.urgency)
            )
        }
        Log.d(TAG, "Restored ${reminders.size} reminder alarm(s) from local storage")
    }

    /** Keep the local store in step after a snooze action. */
    fun updateStoredTrigger(context: Context, reminderId: Int, newTriggerAt: Long) {
        val reminders = ReminderStore.loadReminders(context)
        val updated = reminders.map {
            if (it.id == reminderId) it.copy(triggerAt = newTriggerAt, overdue = false) else it
        }
        ReminderStore.saveReminders(context, updated)
        ReminderStore.clearDeliveredFor(context, reminderId)
    }

    /** Remove a reminder from the local store (after Done). */
    fun removeFromStore(context: Context, reminderId: Int) {
        val reminders = ReminderStore.loadReminders(context).filterNot { it.id == reminderId }
        ReminderStore.saveReminders(context, reminders)
    }
}

/** Speaks reminder text with the phone's built-in TextToSpeech engine. */
object VoiceAnnouncer {

    private const val TAG = "VoiceAnnouncer"
    private var tts: TextToSpeech? = null
    private var ready = false
    private var initializing = false
    private val pending = ArrayDeque<String>()

    /** Speak [text] locally. Does nothing when voice reminders are disabled. */
    fun announce(context: Context, text: String) {
        val appContext = context.applicationContext
        if (!ReminderStore.isVoiceEnabled(appContext)) {
            Log.d(TAG, "Voice reminders are disabled")
            return
        }
        if (text.isBlank()) return
        synchronized(this) {
            if (tts == null) {
                pending.addLast(text)
                if (initializing) return
                initializing = true
                try {
                    tts = TextToSpeech(appContext) { status ->
                        synchronized(VoiceAnnouncer) {
                            initializing = false
                            ready = status == TextToSpeech.SUCCESS
                            if (ready) {
                                configureLanguage()
                                while (ready && pending.isNotEmpty()) {
                                    speak(pending.removeFirst())
                                }
                            } else {
                                Log.w(TAG, "TextToSpeech not available on this device")
                                try {
                                    tts?.shutdown()
                                } catch (_: Exception) {
                                }
                                tts = null
                                pending.clear()
                            }
                        }
                    }
                } catch (e: Exception) {
                    // Background restrictions or a missing engine must never
                    // block notification delivery.
                    Log.w(TAG, "TextToSpeech could not start: ${e.message}")
                    tts = null
                    ready = false
                    initializing = false
                    pending.clear()
                }
            } else if (ready) {
                speak(text)
            } else {
                pending.addLast(text)
            }
        }
    }

    private fun configureLanguage() {
        val engine = tts ?: return
        try {
            val result = engine.setLanguage(Locale.getDefault())
            if (result == TextToSpeech.LANG_MISSING_DATA || result == TextToSpeech.LANG_NOT_SUPPORTED) {
                val fallback = engine.setLanguage(Locale.US)
                if (fallback == TextToSpeech.LANG_MISSING_DATA || fallback == TextToSpeech.LANG_NOT_SUPPORTED) {
                    Log.w(TAG, "No supported TextToSpeech language on this device")
                    ready = false
                    return
                }
            }
            engine.setSpeechRate(0.95f)
        } catch (e: Exception) {
            Log.w(TAG, "TextToSpeech language setup failed: ${e.message}")
            ready = false
        }
    }

    private fun speak(text: String) {
        val engine = tts ?: return
        try {
            // Flush any current speech so overlapping announcements never stack.
            if (engine.isSpeaking) {
                engine.stop()
            }
            val result = engine.speak(text.take(400), TextToSpeech.QUEUE_FLUSH, null, "rajos-${System.nanoTime()}")
            if (result == TextToSpeech.ERROR) {
                Log.w(TAG, "TextToSpeech speak returned ERROR")
            }
        } catch (e: Exception) {
            Log.w(TAG, "TextToSpeech speak failed: ${e.message}")
        }
    }

    fun stop() {
        synchronized(this) {
            try {
                tts?.stop()
            } catch (e: Exception) {
                Log.w(TAG, "TextToSpeech stop failed: ${e.message}")
            }
            pending.clear()
        }
    }

    fun shutdown() {
        synchronized(this) {
            try {
                tts?.stop()
                tts?.shutdown()
            } catch (e: Exception) {
                Log.w(TAG, "TextToSpeech shutdown failed: ${e.message}")
            }
            tts = null
            ready = false
            initializing = false
            pending.clear()
        }
    }
}

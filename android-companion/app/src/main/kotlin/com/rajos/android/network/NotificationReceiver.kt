package com.rajos.android.network

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

/**
 * Receives scheduled reminder alarms and notification actions.
 * All delivery is local: notification + optional TextToSpeech announcement.
 */
class NotificationReceiver : BroadcastReceiver() {

    companion object {
        const val ACTION_TRIGGER = "com.rajos.android.action.REMINDER_TRIGGER"
        const val ACTION_DISMISS = "com.rajos.android.action.REMINDER_DISMISS"
        const val ACTION_SNOOZE_10M = "com.rajos.android.action.REMINDER_SNOOZE_10M"
        const val ACTION_COMPLETE = "com.rajos.android.action.REMINDER_COMPLETE"

        const val EXTRA_REMINDER_ID = "reminder_id"
        const val EXTRA_TITLE = "reminder_title"
        const val EXTRA_MESSAGE = "reminder_message"
        const val EXTRA_URGENCY = "reminder_urgency"

        private const val TAG = "RajOSReminder"
        private const val SNOOZE_MINUTES = 10
    }

    override fun onReceive(context: Context, intent: Intent) {
        val appContext = context.applicationContext
        val reminderId = intent.getIntExtra(EXTRA_REMINDER_ID, 1000)
        val title = intent.getStringExtra(EXTRA_TITLE) ?: "RajOS Reminder"
        val message = intent.getStringExtra(EXTRA_MESSAGE) ?: ""
        val urgency = LocalNotificationService.urgencyFrom(intent.getStringExtra(EXTRA_URGENCY))
        val action = intent.action ?: ACTION_TRIGGER

        when (action) {
            ACTION_DISMISS -> {
                LocalNotificationService.cancelReminder(appContext, reminderId)
                val stored = findStored(appContext, reminderId)
                if (stored != null) {
                    ReminderStore.markOccurrenceDelivered(appContext, reminderId, stored.triggerAt)
                }
                // Mark the reminder dismissed on the backend when online.
                ReminderSyncRepository.dismissAsync(appContext, reminderId)
                Log.d(TAG, "Reminder $reminderId dismissed")
            }

            ACTION_COMPLETE -> {
                LocalNotificationService.cancelReminder(appContext, reminderId)
                val stored = findStored(appContext, reminderId)
                if (stored != null) {
                    ReminderStore.markOccurrenceDelivered(appContext, reminderId, stored.triggerAt)
                }
                LocalNotificationService.removeFromStore(appContext, reminderId)
                // Mark the reminder acknowledged on the backend when online.
                ReminderSyncRepository.acknowledgeAsync(appContext, reminderId)
                Log.d(TAG, "Reminder $reminderId marked done")
            }

            ACTION_SNOOZE_10M -> {
                LocalNotificationService.cancelReminder(appContext, reminderId)
                val newTrigger = System.currentTimeMillis() + SNOOZE_MINUTES * 60 * 1000L
                LocalNotificationService.updateStoredTrigger(appContext, reminderId, newTrigger)
                LocalNotificationService.scheduleReminder(
                    appContext,
                    newTrigger,
                    title,
                    message,
                    reminderId,
                    urgency
                )
                ReminderSyncRepository.snoozeAsync(appContext, reminderId, SNOOZE_MINUTES)
                Log.d(TAG, "Reminder $reminderId snoozed for $SNOOZE_MINUTES minutes")
            }

            else -> handleTrigger(appContext, reminderId, title, message, urgency)
        }
    }

    private fun handleTrigger(
        context: Context,
        reminderId: Int,
        title: String,
        message: String,
        urgency: LocalNotificationService.UrgencyLevel
    ) {
        if (!ReminderStore.isMasterEnabled(context) || !ReminderStore.isNotificationsEnabled(context)) {
            Log.d(TAG, "Reminder $reminderId skipped: reminders are disabled")
            return
        }

        val stored = findStored(context, reminderId)
        if (stored != null &&
            ReminderStore.isOccurrenceDelivered(context, reminderId, stored.triggerAt)
        ) {
            Log.d(TAG, "Reminder $reminderId already delivered for this occurrence")
            return
        }

        // Quiet hours: postpone non-urgent reminders, notify urgent ones silently.
        val inQuietHours = ReminderStore.isInQuietHours(context)
        if (inQuietHours && urgency == LocalNotificationService.UrgencyLevel.NORMAL) {
            val delay = ReminderStore.millisUntilQuietHoursEnd(context)
            if (delay > 0) {
                LocalNotificationService.scheduleReminder(
                    context,
                    System.currentTimeMillis() + delay + 1000L,
                    title,
                    message,
                    reminderId,
                    urgency
                )
                Log.d(TAG, "Reminder $reminderId postponed until quiet hours end")
                return
            }
        }

        if (stored != null) {
            // Prevent repeated notifications for the same occurrence.
            ReminderStore.markOccurrenceDelivered(context, reminderId, stored.triggerAt)
        }

        LocalNotificationService.showReminderNotification(
            context, title, message, reminderId, urgency, quiet = inQuietHours
        )
        if (!inQuietHours && ReminderStore.isVoiceEnabled(context)) {
            VoiceAnnouncer.announce(context, "$title. $message")
        }
        Log.d(TAG, "Reminder $reminderId delivered")
    }

    private fun findStored(context: Context, reminderId: Int): StoredReminder? =
        ReminderStore.loadReminders(context).firstOrNull { it.id == reminderId }
}

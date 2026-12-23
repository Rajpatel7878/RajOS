package com.rajos.android.firebase

import android.content.Context
import android.content.Intent
import android.os.PowerManager
import android.util.Log
import androidx.core.app.JobIntentService
import com.rajos.android.network.LocalNotificationService
import com.rajos.android.network.ReminderSyncRepository
import com.rajos.android.network.ReminderStore

/**
 * Background sync worker: pulls the authenticated user's reminders from the
 * backend, stores them locally and re-schedules local alarms.
 *
 * When the network is unavailable the stored reminders and alarms stay intact.
 */
class SyncService : JobIntentService() {

    override fun onHandleWork(intent: Intent) {
        Log.d(TAG, "SyncService running")

        val powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
        val wakeLock = powerManager.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "RajOS::SyncService::wakeLock"
        )
        wakeLock.acquire(WAKE_LOCK_TIMEOUT_MS)

        try {
            // Restore any pending alarms from persistent storage first. This
            // works offline and after a reboot or app update.
            LocalNotificationService.rescheduleAllFromStore(applicationContext)

            val result = ReminderSyncRepository.syncBlocking(applicationContext)
            if (result.success) {
                Log.d(TAG, "Sync completed: ${result.message}")
                ReminderStore.setLastSyncAt(applicationContext, System.currentTimeMillis())
            } else {
                Log.w(TAG, "Sync failed: ${result.message}. Keeping local reminders.")
            }
        } finally {
            if (wakeLock.isHeld) {
                wakeLock.release()
            }
        }
    }

    companion object {
        const val WORK_ID = 1234
        private const val TAG = "SyncService"
        private const val WAKE_LOCK_TIMEOUT_MS = 10 * 60 * 1000L

        fun enqueueWork(context: Context, intent: Intent = Intent()) {
            enqueueWork(context.applicationContext, SyncService::class.java, WORK_ID, intent)
        }
    }
}

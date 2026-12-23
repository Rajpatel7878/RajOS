package com.rajos.android.firebase

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.rajos.android.network.LocalNotificationService

/**
 * Restores pending reminder alarms after a reboot or an app update, using the
 * persistent local reminder store (not in-memory state), then asks the worker
 * to refresh from the backend when the network is available.
 */
class SyncReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action
        Log.d("SyncReceiver", "Received: $action")
        val appContext = context.applicationContext

        when (action) {
            Intent.ACTION_BOOT_COMPLETED,
            "android.intent.action.QUICKBOOT_POWERON",
            Intent.ACTION_MY_PACKAGE_REPLACED,
            Intent.ACTION_TIME_CHANGED,
            Intent.ACTION_TIMEZONE_CHANGED -> {
                try {
                    LocalNotificationService.rescheduleAllFromStore(appContext)
                } catch (e: Exception) {
                    Log.w("SyncReceiver", "Could not restore alarms: ${e.message}")
                }
                try {
                    SyncService.enqueueWork(appContext)
                } catch (e: Exception) {
                    Log.w("SyncReceiver", "Could not enqueue sync: ${e.message}")
                }
            }

            else -> {
                Log.d("SyncReceiver", "Unknown intent action: $action")
            }
        }
    }
}

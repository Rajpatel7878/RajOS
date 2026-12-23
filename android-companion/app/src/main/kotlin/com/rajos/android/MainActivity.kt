package com.rajos.android

import android.Manifest
import android.app.AlarmManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.Log
import androidx.activity.compose.setContent
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import com.rajos.android.network.AuthRepository
import com.rajos.android.network.FcmTokenRegistrar
import com.rajos.android.network.LocalNotificationService
import com.rajos.android.network.ReminderStore
import com.rajos.android.network.ReminderSyncRepository
import com.rajos.android.network.VoiceAnnouncer
import com.rajos.android.ui.AuthMode
import com.rajos.android.ui.MainScreen
import com.rajos.android.ui.theme.RajOSTheme

class MainActivity : AppCompatActivity() {

    private var permissionsGranted = false

    private lateinit var authRepository: AuthRepository

    // Compose-observable authentication state
    private var loggedInEmail by mutableStateOf<String?>(null)
    private var authDialogVisible by mutableStateOf(false)
    private var authMode by mutableStateOf(AuthMode.LOGIN)
    private var authInProgress by mutableStateOf(false)
    private var authError by mutableStateOf<String?>(null)
    private var syncVersion by mutableIntStateOf(0)
    private var syncStatus by mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        authRepository = AuthRepository(this)

        // A rejected or expired JWT drops the session and asks the user to sign in again.
        AuthRepository.onSessionExpired = {
            loggedInEmail = null
            authMode = AuthMode.LOGIN
            authError = "Your session expired. Please sign in again."
            authDialogVisible = true
        }

        LocalNotificationService.createNotificationChannels(this)
        requestNotificationPermission()
        requestExactAlarmAccess()

        if (FirebaseApp.getApps(this).isEmpty()) {
            Log.w("FCM", "Firebase is not configured (app/google-services.json missing); skipping FCM token retrieval")
        }

        // Restore the saved session, silently renewing the access token with the
        // refresh token when it has expired.
        authRepository.restoreSession { email ->
            loggedInEmail = email
            if (email != null) {
                if (FirebaseApp.getApps(this).isNotEmpty()) {
                    registerFcmToken()
                }
                syncReminders("startup")
            }
        }

        // Set up the Jetpack Compose UI
        setContent {
            RajOSTheme {
                MainScreen(
                    loggedInEmail = loggedInEmail,
                    authDialogVisible = authDialogVisible,
                    authMode = authMode,
                    authInProgress = authInProgress,
                    authError = authError,
                    syncVersion = syncVersion,
                    syncStatus = syncStatus,
                    onLoginClicked = { openAuthDialog(AuthMode.LOGIN) },
                    onSignUpClicked = { openAuthDialog(AuthMode.SIGN_UP) },
                    onAuthModeChange = { mode ->
                        authMode = mode
                        authError = null
                    },
                    onAuthSubmit = { mode, username, email, password ->
                        performAuth(mode, username, email, password)
                    },
                    onAuthDismiss = {
                        if (!authInProgress) {
                            authDialogVisible = false
                            authError = null
                        }
                    },
                    onConnectClicked = { syncReminders("manual") },
                    onLogoutClicked = { handleLogout() }
                )
            }
        }
    }

    override fun onDestroy() {
        AuthRepository.onSessionExpired = null
        VoiceAnnouncer.shutdown()
        super.onDestroy()
    }

    private fun openAuthDialog(mode: AuthMode) {
        authMode = mode
        authError = null
        authDialogVisible = true
    }

    /** Fetch the current FCM token and hand it to the backend, now with the user's JWT. */
    private fun registerFcmToken() {
        FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
            if (task.isSuccessful) {
                val token = task.result
                Log.d("FCM", "FCM token retrieved")
                FcmTokenRegistrar.register(this, token)
            } else {
                Log.d("FCM", "FCM token retrieval failed")
            }
        }
    }

    private fun performAuth(mode: AuthMode, username: String, email: String, password: String) {
        if (email.isBlank() || password.isBlank()) {
            authError = "Email and password are required"
            return
        }
        if (mode == AuthMode.SIGN_UP && username.isBlank()) {
            authError = "Username is required"
            return
        }

        authInProgress = true
        authError = null

        val onResult: (Result<String>) -> Unit = { result ->
            authInProgress = false
            result.onSuccess { signedInEmail ->
                loggedInEmail = signedInEmail
                authDialogVisible = false
                if (FirebaseApp.getApps(this).isNotEmpty()) {
                    registerFcmToken()
                }
                syncReminders("login")
            }.onFailure { error ->
                authError = error.message ?: "Authentication failed"
            }
        }

        when (mode) {
            AuthMode.LOGIN -> authRepository.login(email.trim(), password, onResult)
            AuthMode.SIGN_UP -> authRepository.register(username.trim(), email.trim(), password, onResult)
        }
    }

    /** Request permission to post notifications (Android 13+). */
    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED
            ) {
                ActivityCompat.requestPermissions(
                    this,
                    arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                    1001
                )
            }
        }
    }

    /** Ask for exact-alarm access where Android requires it. Falls back to inexact alarms. */
    private fun requestExactAlarmAccess() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val alarmManager = getSystemService(AlarmManager::class.java)
            if (!alarmManager.canScheduleExactAlarms()) {
                try {
                    startActivity(
                        Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM).apply {
                            data = Uri.parse("package:$packageName")
                        }
                    )
                } catch (e: Exception) {
                    Log.w("Permissions", "Could not open exact alarm settings: ${e.message}")
                }
            }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 1001) {
            if (grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                Log.d("Permissions", "Notification permission granted")
                permissionsGranted = true
            } else {
                Log.d("Permissions", "Notification permission denied")
            }
        }
    }

    private fun syncReminders(reason: String) {
        if (loggedInEmail == null) return
        syncStatus = "Syncing…"
        ReminderSyncRepository.syncAsync(this) { result ->
            syncStatus = if (result.success) {
                "Synced ${result.reminderCount} reminder(s)"
            } else {
                "Offline: using saved reminders"
            }
            syncVersion += 1
            Log.d("MainActivity", "Reminder sync ($reason): ${result.message}")
        }
    }

    private fun handleLogout() {
        authRepository.logout()
        // Remove the previous user's local reminders and alarms.
        ReminderStore.loadReminders(this).forEach {
            LocalNotificationService.cancelReminder(this, it.id)
        }
        ReminderStore.saveReminders(this, emptyList())
        loggedInEmail = null
        syncStatus = null
        syncVersion += 1
        Log.d("MainActivity", "Signed out")
    }
}

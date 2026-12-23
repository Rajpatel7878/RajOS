package com.rajos.android.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import com.rajos.android.network.PhoneOtpRepository
import com.rajos.android.network.ReminderStore
import com.rajos.android.network.ReminderSyncRepository
import com.rajos.android.network.ReminderTime
import com.rajos.android.network.VoiceAnnouncer
import org.json.JSONObject

/** Which form the authentication dialog shows. */
enum class AuthMode { LOGIN, SIGN_UP }

@Composable
fun MainScreen(
    loggedInEmail: String?,
    authDialogVisible: Boolean,
    authMode: AuthMode,
    authInProgress: Boolean,
    authError: String?,
    syncVersion: Int,
    syncStatus: String?,
    onLoginClicked: () -> Unit,
    onSignUpClicked: () -> Unit,
    onAuthModeChange: (AuthMode) -> Unit,
    onAuthSubmit: (mode: AuthMode, username: String, email: String, password: String) -> Unit,
    onAuthDismiss: () -> Unit,
    onConnectClicked: () -> Unit,
    onLogoutClicked: () -> Unit
) {
    val context = LocalContext.current

    // Bitmask of granted permissions, see checkAllPermissions()
    val permissionsStatus by remember(syncVersion) { mutableIntStateOf(checkAllPermissions(context)) }
    val allPermissionsGranted = permissionsStatus == ALL_PERMISSIONS

    // Persistent local settings, refreshed after every sync.
    var voiceAnnouncements by remember(syncVersion) { mutableStateOf(ReminderStore.isVoiceEnabled(context)) }
    var pushNotifications by remember(syncVersion) { mutableStateOf(ReminderStore.isNotificationsEnabled(context)) }
    var quietHours by remember(syncVersion) {
        mutableStateOf(ReminderStore.getString(context, ReminderStore.KEY_QUIET_START, null) != null)
    }
    val storedReminders = remember(syncVersion) {
        ReminderStore.loadReminders(context).sortedBy { it.triggerAt }
    }
    val lastSyncAt = remember(syncVersion) { ReminderStore.lastSyncAt(context) }

    fun persistPreference(patch: JSONObject) {
        ReminderSyncRepository.updatePreferenceAsync(context, patch)
    }

    if (authDialogVisible) {
        AuthDialog(
            mode = authMode,
            inProgress = authInProgress,
            errorMessage = authError,
            onModeChange = onAuthModeChange,
            onDismiss = onAuthDismiss,
            onSubmit = onAuthSubmit
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        // App header
        Text(
            text = "RajOS Personal Assistant",
            style = MaterialTheme.typography.headlineSmall
        )

        // Permission status banner
        if (!allPermissionsGranted) {
            Card(
                modifier = Modifier.fillMaxWidth(),
                elevation = CardDefaults.cardElevation(defaultElevation = 4.dp),
                colors = CardDefaults.cardColors(containerColor = Color(0xFFFFE6E6))
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Text(
                        text = "\u26A0\uFE0F Notification permission is required for reminders. Please enable it in settings.",
                        style = MaterialTheme.typography.bodyMedium
                    )
                    Spacer(modifier = Modifier.height(8.dp))
                    Button(onClick = { openAppSettings(context) }) {
                        Text("Open Settings")
                    }
                }
            }
        }

        // Connection / account card
        Card(
            modifier = Modifier.fillMaxWidth(),
            elevation = CardDefaults.cardElevation(defaultElevation = 8.dp)
        ) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text(
                    text = "Account",
                    style = MaterialTheme.typography.titleMedium
                )
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    text = loggedInEmail?.let { "Signed in as $it" } ?: "Not signed in",
                    style = MaterialTheme.typography.bodyMedium,
                    color = if (loggedInEmail == null) {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    } else {
                        MaterialTheme.colorScheme.primary
                    }
                )
                Spacer(modifier = Modifier.height(16.dp))

                Button(
                    onClick = onConnectClicked,
                    modifier = Modifier.fillMaxWidth(),
                    enabled = allPermissionsGranted && loggedInEmail != null
                ) {
                    Text("Sync Reminders")
                }

                if (!syncStatus.isNullOrBlank()) {
                    Text(
                        text = syncStatus,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(top = 8.dp)
                    )
                }
                if (lastSyncAt > 0L) {
                    Text(
                        text = "Last sync: ${ReminderTime.formatLocal(lastSyncAt)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = 4.dp)
                    )
                }

                if (!allPermissionsGranted) {
                    Text(
                        text = "\u26A0\uFE0F Enable permissions first",
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(top = 8.dp)
                    )
                }

                Spacer(modifier = Modifier.height(8.dp))

                Button(
                    onClick = onLoginClicked,
                    modifier = Modifier.fillMaxWidth(),
                    enabled = allPermissionsGranted && loggedInEmail == null
                ) {
                    Text("Login")
                }

                Spacer(modifier = Modifier.height(8.dp))

                Button(
                    onClick = onSignUpClicked,
                    modifier = Modifier.fillMaxWidth(),
                    enabled = allPermissionsGranted && loggedInEmail == null
                ) {
                    Text("Create Account")
                }

                Spacer(modifier = Modifier.height(8.dp))

                Button(
                    onClick = onLogoutClicked,
                    modifier = Modifier.fillMaxWidth(),
                    enabled = allPermissionsGranted && loggedInEmail != null
                ) {
                    Text("Logout")
                }
            }
        }

        PhoneSignInCard()

        // Reminders section
        Card(
            modifier = Modifier.fillMaxWidth(),
            elevation = CardDefaults.cardElevation(defaultElevation = 8.dp)
        ) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text(
                    text = "Upcoming Reminders",
                    style = MaterialTheme.typography.titleMedium
                )
                Spacer(modifier = Modifier.height(16.dp))

                if (storedReminders.isEmpty()) {
                    Text(
                        text = if (loggedInEmail == null) {
                            "Sign in and sync to see reminders"
                        } else {
                            "No active reminders"
                        },
                        style = MaterialTheme.typography.bodyMedium
                    )
                } else {
                    storedReminders.take(6).forEach { reminder ->
                        Column(modifier = Modifier.padding(vertical = 4.dp)) {
                            Text(
                                text = reminder.title,
                                style = MaterialTheme.typography.bodyLarge
                            )
                            Text(
                                text = reminder.message,
                                style = MaterialTheme.typography.bodySmall
                            )
                            Text(
                                text = ReminderTime.formatLocal(reminder.triggerAt),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.primary
                            )
                        }
                        HorizontalDivider(modifier = Modifier.padding(vertical = 4.dp))
                    }
                }
            }
        }

        // Settings section
        Card(
            modifier = Modifier.fillMaxWidth(),
            elevation = CardDefaults.cardElevation(defaultElevation = 8.dp)
        ) {
            Column(modifier = Modifier.padding(16.dp)) {
                Text(
                    text = "Settings",
                    style = MaterialTheme.typography.titleMedium
                )
                Spacer(modifier = Modifier.height(16.dp))

                SettingRow(
                    title = "Voice Announcements",
                    subtitle = "Spoken with local TextToSpeech",
                    checked = voiceAnnouncements,
                    enabled = allPermissionsGranted,
                    onCheckedChange = { checked ->
                        voiceAnnouncements = checked
                        ReminderStore.setBool(context, ReminderStore.KEY_VOICE_ENABLED, checked)
                        if (!checked) VoiceAnnouncer.stop()
                        persistPreference(JSONObject().put("voice_reminders", checked))
                    }
                )

                HorizontalDivider(modifier = Modifier.padding(vertical = 8.dp))

                SettingRow(
                    title = "Task Notifications",
                    subtitle = "Local reminders and Firebase push",
                    checked = pushNotifications,
                    enabled = allPermissionsGranted,
                    onCheckedChange = { checked ->
                        pushNotifications = checked
                        ReminderStore.setBool(context, ReminderStore.KEY_NOTIFICATIONS_ENABLED, checked)
                        persistPreference(JSONObject().put("task_notifications", checked))
                    }
                )

                HorizontalDivider(modifier = Modifier.padding(vertical = 8.dp))

                SettingRow(
                    title = "Quiet Hours",
                    subtitle = "Postpone normal reminders during sleep",
                    checked = quietHours,
                    enabled = allPermissionsGranted,
                    onCheckedChange = { checked ->
                        quietHours = checked
                        val start = if (checked) "22:00" else null
                        val end = if (checked) "06:00" else null
                        ReminderStore.setString(context, ReminderStore.KEY_QUIET_START, start)
                        ReminderStore.setString(context, ReminderStore.KEY_QUIET_END, end)
                        val patch = JSONObject()
                        patch.put("quiet_hours_start", start ?: JSONObject.NULL)
                        patch.put("quiet_hours_end", end ?: JSONObject.NULL)
                        persistPreference(patch)
                    }
                )
            }
        }
    }
}

@Composable
private fun PhoneSignInCard() {
    val context = LocalContext.current
    val repository = remember { PhoneOtpRepository(context) }

    var phone by rememberSaveable { mutableStateOf("+91") }
    var code by rememberSaveable { mutableStateOf("") }
    var status by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var delivered by remember { mutableStateOf<PhoneOtpRepository.Delivery?>(null) }

    fun sendCode() {
        busy = true
        status = "Asking the server for a code..."
        repository.requestCode(phone.trim()) { result ->
            result.onSuccess { delivery ->
                delivered = delivery
                repository.sendSms(delivery)
                    .onSuccess {
                        status = "SMS sent from this phone to ${delivery.phone}. The code is read aloud."
                        VoiceAnnouncer.announce(context, "Your RajOS code is ${delivery.code}. I repeat: ${delivery.code}.")
                    }
                    .onFailure { status = "The SMS could not be sent: ${it.message}" }
            }.onFailure { status = "Could not get a code: ${it.message}" }
            busy = false
        }
    }

    val smsPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) sendCode() else status = "SMS permission is needed to send the code."
    }

    Card(
        modifier = Modifier.fillMaxWidth(),
        elevation = CardDefaults.cardElevation(defaultElevation = 8.dp)
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Text(text = "Phone Sign-in", style = MaterialTheme.typography.titleMedium)
            Spacer(modifier = Modifier.height(8.dp))
            Text(
                text = "This phone sends the code by SMS and reads it aloud.",
                style = MaterialTheme.typography.bodySmall
            )
            Spacer(modifier = Modifier.height(12.dp))

            OutlinedTextField(
                value = phone,
                onValueChange = { phone = it },
                label = { Text("Phone number") },
                singleLine = true,
                enabled = !busy,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone),
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(modifier = Modifier.height(8.dp))

            Button(
                onClick = {
                    if (ContextCompat.checkSelfPermission(context, Manifest.permission.SEND_SMS)
                        == PackageManager.PERMISSION_GRANTED
                    ) {
                        sendCode()
                    } else {
                        smsPermission.launch(Manifest.permission.SEND_SMS)
                    }
                },
                enabled = !busy && phone.trim().length >= 8,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(if (busy) "Working..." else "Send code by SMS")
            }

            Spacer(modifier = Modifier.height(12.dp))

            OutlinedTextField(
                value = code,
                onValueChange = { code = it },
                label = { Text("Code from the SMS") },
                singleLine = true,
                enabled = !busy,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(modifier = Modifier.height(8.dp))

            Button(
                onClick = {
                    busy = true
                    status = "Checking the code..."
                    repository.verifyCode(phone.trim(), code.trim()) { result ->
                        result.onSuccess { user ->
                            status = "Signed in as $user."
                            VoiceAnnouncer.announce(context, "Code accepted. You are signed in.")
                        }.onFailure { status = "The code was not accepted: ${it.message}" }
                        busy = false
                    }
                },
                enabled = !busy && delivered != null && code.trim().length >= 4,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("Verify code")
            }

            if (status.isNotBlank()) {
                Spacer(modifier = Modifier.height(8.dp))
                Text(text = status, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
private fun AuthDialog(
    mode: AuthMode,
    inProgress: Boolean,
    errorMessage: String?,
    onModeChange: (AuthMode) -> Unit,
    onDismiss: () -> Unit,
    onSubmit: (mode: AuthMode, username: String, email: String, password: String) -> Unit
) {
    var username by rememberSaveable { mutableStateOf("") }
    var email by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var confirmPassword by rememberSaveable { mutableStateOf("") }

    var usernameError by rememberSaveable { mutableStateOf<String?>(null) }
    var emailError by rememberSaveable { mutableStateOf<String?>(null) }
    var passwordError by rememberSaveable { mutableStateOf<String?>(null) }
    var confirmPasswordError by rememberSaveable { mutableStateOf<String?>(null) }

    val isSignUp = mode == AuthMode.SIGN_UP

    fun validateAndSubmit() {
        usernameError = if (isSignUp) AuthValidation.username(username) else null
        emailError = AuthValidation.email(email)
        passwordError = if (isSignUp) {
            AuthValidation.password(password)
        } else {
            AuthValidation.requiredPassword(password)
        }
        confirmPasswordError = if (isSignUp) {
            AuthValidation.confirmPassword(password, confirmPassword)
        } else {
            null
        }

        if (usernameError == null && emailError == null &&
            passwordError == null && confirmPasswordError == null
        ) {
            onSubmit(mode, username.trim(), email.trim(), password)
        }
    }

    fun clearErrors() {
        usernameError = null
        emailError = null
        passwordError = null
        confirmPasswordError = null
    }

    AlertDialog(
        onDismissRequest = { if (!inProgress) onDismiss() },
        title = { Text(if (isSignUp) "Create your RajOS account" else "Sign in to RajOS") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (isSignUp) {
                    OutlinedTextField(
                        value = username,
                        onValueChange = {
                            username = it
                            if (usernameError != null) {
                                usernameError = AuthValidation.username(it)
                            }
                        },
                        label = { Text("Username") },
                        singleLine = true,
                        enabled = !inProgress,
                        isError = usernameError != null,
                        supportingText = {
                            usernameError?.let { Text(it) }
                        },
                        modifier = Modifier.fillMaxWidth()
                    )
                }
                OutlinedTextField(
                    value = email,
                    onValueChange = {
                        email = it
                        if (emailError != null) {
                            emailError = AuthValidation.email(it)
                        }
                    },
                    label = { Text("Email") },
                    singleLine = true,
                    enabled = !inProgress,
                    isError = emailError != null,
                    supportingText = {
                        emailError?.let { Text(it) }
                    },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = password,
                    onValueChange = {
                        password = it
                        if (passwordError != null) {
                            passwordError = if (isSignUp) {
                                AuthValidation.password(it)
                            } else {
                                AuthValidation.requiredPassword(it)
                            }
                        }
                    },
                    label = { Text("Password") },
                    singleLine = true,
                    enabled = !inProgress,
                    isError = passwordError != null,
                    supportingText = {
                        if (passwordError != null) {
                            Text(passwordError!!)
                        } else if (isSignUp) {
                            Text(AuthValidation.PASSWORD_HINT)
                        }
                    },
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    modifier = Modifier.fillMaxWidth()
                )
                if (isSignUp) {
                    OutlinedTextField(
                        value = confirmPassword,
                        onValueChange = {
                            confirmPassword = it
                            if (confirmPasswordError != null) {
                                confirmPasswordError =
                                    AuthValidation.confirmPassword(password, it)
                            }
                        },
                        label = { Text("Confirm password") },
                        singleLine = true,
                        enabled = !inProgress,
                        isError = confirmPasswordError != null,
                        supportingText = {
                            confirmPasswordError?.let { Text(it) }
                        },
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                        modifier = Modifier.fillMaxWidth()
                    )
                }
                if (errorMessage != null) {
                    Text(
                        text = errorMessage,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error
                    )
                }
                TextButton(
                    onClick = {
                        clearErrors()
                        onModeChange(if (isSignUp) AuthMode.LOGIN else AuthMode.SIGN_UP)
                    },
                    enabled = !inProgress
                ) {
                    Text(
                        if (isSignUp) {
                            "Already have an account? Sign in"
                        } else {
                            "New here? Create an account"
                        }
                    )
                }
            }
        },
        confirmButton = {
            if (inProgress) {
                CircularProgressIndicator(
                    modifier = Modifier
                        .padding(horizontal = 16.dp)
                        .size(24.dp),
                    strokeWidth = 2.dp
                )
            } else {
                TextButton(onClick = { validateAndSubmit() }) {
                    Text(if (isSignUp) "Create account" else "Sign in")
                }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !inProgress) {
                Text("Cancel")
            }
        }
    )
}

@Composable
private fun SettingRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    enabled: Boolean,
    onCheckedChange: (Boolean) -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(text = title, style = MaterialTheme.typography.bodyLarge)
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
        Spacer(modifier = Modifier.width(8.dp))
        Switch(
            checked = checked,
            onCheckedChange = onCheckedChange,
            enabled = enabled
        )
    }
}

private fun openAppSettings(context: Context) {
    val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
        data = Uri.fromParts("package", context.packageName, null)
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
    context.startActivity(intent)
}

private const val PERMISSION_NOTIFICATIONS = 2
private const val ALL_PERMISSIONS = PERMISSION_NOTIFICATIONS

/**
 * Check the critical permission and return a bitmask:
 * Bit 1 (2): Notification permission (POST_NOTIFICATIONS)
 * Exact-alarm access is a special setting; the app falls back to inexact alarms
 * when it is not granted, so it does not block the UI.
 */
private fun checkAllPermissions(context: Context): Int {
    var result = 0

    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS)
            == PackageManager.PERMISSION_GRANTED
        ) {
            result = result or PERMISSION_NOTIFICATIONS
        }
    } else {
        // On older Android versions notifications are enabled by default
        result = result or PERMISSION_NOTIFICATIONS
    }

    return result
}

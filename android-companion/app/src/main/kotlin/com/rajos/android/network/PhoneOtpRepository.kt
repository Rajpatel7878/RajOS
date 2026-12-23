package com.rajos.android.network

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.telephony.SmsManager
import android.util.Log
import com.rajos.android.BuildConfig
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/**
 * Phone sign-in with a code that the phone itself sends by SMS.
 *
 * The backend has no SMS provider, so it hands the code back to this app. The app
 * sends the SMS from the phone's SIM, speaks the code, and then verifies it.
 */
class PhoneOtpRepository(context: Context) {

    private val appContext = context.applicationContext
    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    /** Code and SMS text for one phone number, ready to send from the SIM. */
    data class Delivery(val phone: String, val code: String, val smsBody: String)

    fun requestCode(phone: String, onResult: (Result<Delivery>) -> Unit) {
        executor.execute {
            val result = runCatching {
                val json = post("/auth/phone/send-otp", JSONObject().put("phone", phone).put("deliver_by", "device"))
                Delivery(
                    phone = json.optString("phone", phone),
                    code = json.optString("otp"),
                    smsBody = json.optString("sms_body"),
                )
            }
            mainHandler.post { onResult(result) }
        }
    }

    /** Send the SMS from this phone's SIM. Must be called after SEND_SMS is granted. */
    fun sendSms(delivery: Delivery): Result<Unit> = runCatching {
        val manager = if (android.os.Build.VERSION.SDK_INT >= 31) {
            appContext.getSystemService(SmsManager::class.java)
        } else {
            @Suppress("DEPRECATION")
            SmsManager.getDefault()
        }
        manager.sendTextMessage(delivery.phone, null, delivery.smsBody, null, null)
        Log.i(TAG, "OTP SMS sent to ${delivery.phone}")
    }

    /** Verify the code and save the returned session. */
    fun verifyCode(phone: String, code: String, onResult: (Result<String>) -> Unit) {
        executor.execute {
            val result = runCatching {
                val json = post("/auth/phone/verify-otp", JSONObject().put("phone", phone).put("otp", code))
                val token = json.optString("access_token").takeIf { it.isNotBlank() }
                    ?: throw IllegalStateException("The server did not return a login token.")
                FcmTokenRegistrar.saveAuthToken(appContext, token)
                FcmTokenRegistrar.invalidateRegistration(appContext)
                val user = json.optJSONObject("user")?.optString("username").orEmpty()
                user.ifBlank { phone }
            }
            mainHandler.post { onResult(result) }
        }
    }

    private fun post(path: String, payload: JSONObject): JSONObject {
        var connection: HttpURLConnection? = null
        try {
            connection = (URL(BuildConfig.BACKEND_BASE_URL + path).openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = TIMEOUT_MS
                readTimeout = TIMEOUT_MS
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                setRequestProperty("Accept", "application/json")
                if (BuildConfig.DEVICE_TOKEN.isNotBlank()) {
                    setRequestProperty("X-Device-Token", BuildConfig.DEVICE_TOKEN)
                }
            }
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }

            val code = connection.responseCode
            val body = (if (code in 200..299) connection.inputStream else connection.errorStream)
                ?.bufferedReader()
                ?.use { it.readText() }
                .orEmpty()

            if (code !in 200..299) {
                val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Request failed (HTTP $code)")
            }
            return JSONObject(body)
        } finally {
            connection?.disconnect()
        }
    }

    companion object {
        private const val TAG = "PhoneOtpRepository"
        private const val TIMEOUT_MS = 15_000
    }
}

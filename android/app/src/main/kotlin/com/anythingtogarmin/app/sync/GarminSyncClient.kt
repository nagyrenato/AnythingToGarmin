package com.anythingtogarmin.app.sync

import com.anythingtogarmin.app.fit.FitConstants
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.FormBody
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.URLDecoder
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Base64
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.abs

data class GarminUploadResult(
    val success: Boolean,
    val message: String,
    val activityId: String? = null,
    val isDuplicate: Boolean = false,
)

data class GarminDeviceProfile(
    val displayName: String = "Venu 4 - 45mm",
    val productId: Int = FitConstants.GARMIN_PRODUCT_VENU_4,
    val serialNumber: Long = FitConstants.UPLOAD_DEVICE_SERIAL,
    val softwareVersion: Int = FitConstants.GARMIN_SW_VERSION,
    val partNumber: String = "006-B4643-00",
)

data class GarminLoginState(
    val ok: Boolean,
    val message: String,
    val needsMfa: Boolean = false,
)

/**
 * Pure-Kotlin Garmin Connect SSO + OAuth1/OAuth2 + .FIT Activity Uploader.
 * Direct port of garmin_sync.py using OkHttp + HMAC-SHA1 OAuth1 signing.
 */
class GarminSyncClient(private val tokenDir: File) {
    companion object {
        private const val OAUTH_CONSUMER_URL = "https://thegarth.s3.amazonaws.com/oauth_consumer.json"
        private const val DEFAULT_CONSUMER_KEY = "fc3e99d2-118c-44b8-8ae3-03370dde24c0"
        private const val DEFAULT_CONSUMER_SECRET = "E08WAR897WEy2knn7aFBrvegVAf0AFdWBBF"
        private const val UA_MOBILE = "com.garmin.android.apps.connectmobile"
        private const val UA_BROWSER =
            "Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro XL) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36"
    }

    private val domain = "garmin.com"
    private var oauth1: JSONObject? = null
    private var oauth2: JSONObject? = null
    var deviceProfile: GarminDeviceProfile = GarminDeviceProfile()
        private set

    // Pending MFA session state for interactive 2FA login in the app
    private var mfaClient: OkHttpClient? = null
    private var mfaReferer: String = ""
    private var mfaCsrf: String = ""
    private var mfaEmail: String = ""
    private var mfaConsumerKey: String = DEFAULT_CONSUMER_KEY
    private var mfaConsumerSecret: String = DEFAULT_CONSUMER_SECRET

    private val http = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    init {
        loadTokens()
        loadCachedDeviceProfile()
    }

    val isAuthenticated: Boolean
        get() = oauth1 != null && !oauth1!!.optString("oauth_token").isNullOrBlank() &&
            !oauth1!!.optString("oauth_token_secret").isNullOrBlank()

    val userEmail: String
        get() = oauth1?.optString("user_email", "") ?: ""

    private fun loadTokens() {
        val o1 = File(tokenDir, "oauth1_token.json")
        val o2 = File(tokenDir, "oauth2_token.json")
        if (o1.isFile) {
            runCatching { oauth1 = JSONObject(o1.readText()) }
            if (o2.isFile) runCatching { oauth2 = JSONObject(o2.readText()) }
        }
    }

    private fun saveTokens() {
        tokenDir.mkdirs()
        oauth1?.let { File(tokenDir, "oauth1_token.json").writeText(it.toString(2)) }
        oauth2?.let { File(tokenDir, "oauth2_token.json").writeText(it.toString(2)) }
    }

    fun logout() {
        oauth1 = null
        oauth2 = null
        File(tokenDir, "oauth1_token.json").delete()
        File(tokenDir, "oauth2_token.json").delete()
    }

    private fun loadCachedDeviceProfile() {
        val f = File(tokenDir, "device_profile.json")
        if (f.isFile) {
            runCatching {
                val d = JSONObject(f.readText())
                deviceProfile = GarminDeviceProfile(
                    displayName = d.optString("display_name", "Venu 4 - 45mm"),
                    productId = d.optInt("product_id", FitConstants.GARMIN_PRODUCT_VENU_4),
                    serialNumber = FitConstants.UPLOAD_DEVICE_SERIAL,
                    softwareVersion = d.optInt("software_version", FitConstants.GARMIN_SW_VERSION),
                    partNumber = d.optString("part_number", "006-B4643-00"),
                )
            }
        }
    }

    private fun saveCachedDeviceProfile() {
        tokenDir.mkdirs()
        val j = JSONObject()
            .put("display_name", deviceProfile.displayName)
            .put("product_id", deviceProfile.productId)
            .put("serial_number", deviceProfile.serialNumber)
            .put("software_version", deviceProfile.softwareVersion)
            .put("part_number", deviceProfile.partNumber)
        File(tokenDir, "device_profile.json").writeText(j.toString(2))
    }

    private fun getConsumerCredentials(): Pair<String, String> {
        runCatching {
            val req = Request.Builder().url(OAUTH_CONSUMER_URL).build()
            http.newCall(req).execute().use { r ->
                if (r.isSuccessful) {
                    val d = JSONObject(r.body!!.string())
                    return d.getString("consumer_key") to d.getString("consumer_secret")
                }
            }
        }
        return DEFAULT_CONSUMER_KEY to DEFAULT_CONSUMER_SECRET
    }

    // Minimal RFC 5849 OAuth1 HMAC-SHA1 Authorization header builder
    private fun pctEncode(s: String): String =
        URLEncoder.encode(s, "UTF-8").replace("+", "%20").replace("*", "%2A").replace("%7E", "~")

    private fun signOAuth1Header(
        method: String,
        baseUrl: String,
        queryParams: Map<String, String>,
        bodyParams: Map<String, String>,
        consumerKey: String,
        consumerSecret: String,
        token: String? = null,
        tokenSecret: String? = null,
    ): String {
        val oauthParams = linkedMapOf(
            "oauth_consumer_key" to consumerKey,
            "oauth_nonce" to UUID.randomUUID().toString().replace("-", ""),
            "oauth_signature_method" to "HMAC-SHA1",
            "oauth_timestamp" to (System.currentTimeMillis() / 1000L).toString(),
            "oauth_version" to "1.0",
        )
        if (!token.isNullOrEmpty()) oauthParams["oauth_token"] = token

        val allParams = mutableListOf<Pair<String, String>>()
        for ((k, v) in queryParams) allParams.add(pctEncode(k) to pctEncode(v))
        for ((k, v) in bodyParams) allParams.add(pctEncode(k) to pctEncode(v))
        for ((k, v) in oauthParams) allParams.add(pctEncode(k) to pctEncode(v))
        allParams.sortWith(compareBy({ it.first }, { it.second }))

        val paramStr = allParams.joinToString("&") { "${it.first}=${it.second}" }
        val baseStr = "${method.uppercase()}&${pctEncode(baseUrl)}&${pctEncode(paramStr)}"
        val signingKey = "${pctEncode(consumerSecret)}&${pctEncode(tokenSecret ?: "")}"

        val mac = Mac.getInstance("HmacSHA1")
        mac.init(SecretKeySpec(signingKey.toByteArray(Charsets.UTF_8), "HmacSHA1"))
        val sig = Base64.getEncoder().encodeToString(mac.doFinal(baseStr.toByteArray(Charsets.UTF_8)))
        oauthParams["oauth_signature"] = sig

        return "OAuth " + oauthParams.entries.joinToString(", ") { "${pctEncode(it.key)}=\"${pctEncode(it.value)}\"" }
    }

    private fun createCookieClient(): OkHttpClient {
        val jar = object : CookieJar {
            private val store = HashMap<String, MutableList<Cookie>>()
            override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
                val list = store.getOrPut(url.host) { mutableListOf() }
                for (c in cookies) {
                    list.removeAll { it.name == c.name }
                    list.add(c)
                }
            }
            override fun loadForRequest(url: HttpUrl): List<Cookie> {
                val out = mutableListOf<Cookie>()
                for ((host, list) in store) {
                    if (url.host == host || url.host.endsWith(".$host")) out.addAll(list)
                }
                return out
            }
        }
        return OkHttpClient.Builder()
            .cookieJar(jar)
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(25, TimeUnit.SECONDS)
            .build()
    }

    fun startLogin(email: String, password: String): GarminLoginState {
        return try {
            val (ck, cs) = getConsumerCredentials()
            val ssoBase = "https://sso.$domain/sso"
            val ssoEmbed = "$ssoBase/embed"
            val sess = createCookieClient()

            val embedUrl = "$ssoEmbed?id=gauth-widget&embedWidget=true&gauthHost=${URLEncoder.encode(ssoBase, "UTF-8")}"
            val rEmbed = sess.newCall(Request.Builder().url(embedUrl).header("User-Agent", UA_BROWSER).build()).execute()
            val embedFinalUrl = rEmbed.request.url.toString()
            rEmbed.close()

            val signinQuery = "id=gauth-widget&embedWidget=true" +
                "&gauthHost=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&service=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&source=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&redirectAfterAccountLoginUrl=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&redirectAfterAccountCreationUrl=${URLEncoder.encode(ssoEmbed, "UTF-8")}"
            val signinUrl = "$ssoBase/signin?$signinQuery"

            val rGet = sess.newCall(
                Request.Builder().url(signinUrl).header("User-Agent", UA_BROWSER).header("Referer", embedFinalUrl).build()
            ).execute()
            val getHtml = rGet.body?.string() ?: ""
            val getFinalUrl = rGet.request.url.toString()
            rGet.close()

            val csrf = Regex("""name="_csrf"\s+value="(.+?)"""").find(getHtml)?.groupValues?.get(1)
                ?: return GarminLoginState(false, "Could not find CSRF token on Garmin SSO page.")

            val form = FormBody.Builder()
                .add("username", email)
                .add("password", password)
                .add("embed", "true")
                .add("_csrf", csrf)
                .build()
            val rPost = sess.newCall(
                Request.Builder().url(signinUrl).post(form)
                    .header("User-Agent", UA_BROWSER)
                    .header("Referer", getFinalUrl)
                    .build()
            ).execute()
            val postHtml = rPost.body?.string() ?: ""
            val postFinalUrl = rPost.request.url.toString()
            rPost.close()

            val title = Regex("""<title>(.+?)</title>""", RegexOption.IGNORE_CASE).find(postHtml)?.groupValues?.get(1)?.trim() ?: ""
            if ("MFA" in title.uppercase() || "verifyMFA" in postFinalUrl) {
                mfaClient = sess
                mfaReferer = postFinalUrl
                mfaCsrf = Regex("""name="_csrf"\s+value="(.+?)"""").find(postHtml)?.groupValues?.get(1) ?: csrf
                mfaEmail = email
                mfaConsumerKey = ck
                mfaConsumerSecret = cs
                return GarminLoginState(false, "Enter your Garmin 2FA/MFA code.", needsMfa = true)
            }
            finishLoginFromHtml(sess, postHtml, title, email, ck, cs)
        } catch (e: Exception) {
            GarminLoginState(false, "Garmin login error: ${e.message}")
        }
    }

    fun submitMfaCode(code: String): GarminLoginState {
        val sess = mfaClient ?: return GarminLoginState(false, "No pending MFA session — start login again.")
        return try {
            val ssoBase = "https://sso.$domain/sso"
            val ssoEmbed = "$ssoBase/embed"
            val q = "id=gauth-widget&embedWidget=true" +
                "&gauthHost=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&service=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&source=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&redirectAfterAccountLoginUrl=${URLEncoder.encode(ssoEmbed, "UTF-8")}" +
                "&redirectAfterAccountCreationUrl=${URLEncoder.encode(ssoEmbed, "UTF-8")}"
            val mfaUrl = "$ssoBase/verifyMFA/loginEnterMfaCode?$q"
            val form = FormBody.Builder()
                .add("mfa-code", code.trim())
                .add("embed", "true")
                .add("_csrf", mfaCsrf)
                .add("fromPage", "setupEnterMfaCode")
                .build()
            val rPost = sess.newCall(
                Request.Builder().url(mfaUrl).post(form)
                    .header("User-Agent", UA_BROWSER)
                    .header("Referer", mfaReferer)
                    .build()
            ).execute()
            val html = rPost.body?.string() ?: ""
            rPost.close()
            val title = Regex("""<title>(.+?)</title>""", RegexOption.IGNORE_CASE).find(html)?.groupValues?.get(1)?.trim() ?: ""
            finishLoginFromHtml(sess, html, title, mfaEmail, mfaConsumerKey, mfaConsumerSecret)
        } catch (e: Exception) {
            GarminLoginState(false, "MFA error: ${e.message}")
        } finally {
            mfaClient = null
        }
    }

    private fun finishLoginFromHtml(
        sess: OkHttpClient,
        html: String,
        title: String,
        email: String,
        ck: String,
        cs: String,
    ): GarminLoginState {
        val ticket = Regex("""embed\?ticket=([^"]+)"""").find(html)?.groupValues?.get(1)
            ?: return GarminLoginState(false, "Garmin SSO did not return a ticket (${title.ifBlank { "check credentials" }}).")

        val preauthBase = "https://connectapi.$domain/oauth-service/oauth/preauthorized"
        val qParams = linkedMapOf(
            "ticket" to ticket,
            "login-url" to "https://sso.$domain/sso/embed",
            "accepts-mfa-tokens" to "true",
        )
        val authHdr = signOAuth1Header("GET", preauthBase, qParams, emptyMap(), ck, cs)
        val fullUrl = "$preauthBase?ticket=${URLEncoder.encode(ticket, "UTF-8")}&login-url=${URLEncoder.encode("https://sso.$domain/sso/embed", "UTF-8")}&accepts-mfa-tokens=true"
        val rO1 = sess.newCall(
            Request.Builder().url(fullUrl).header("Authorization", authHdr).header("User-Agent", UA_MOBILE).build()
        ).execute()
        val o1Body = rO1.body?.string() ?: ""
        if (!rO1.isSuccessful) { rO1.close(); return GarminLoginState(false, "OAuth1 exchange HTTP ${rO1.code}") }
        rO1.close()

        val parsed = o1Body.split("&").mapNotNull {
            val parts = it.split("=", limit = 2)
            if (parts.size == 2) URLDecoder.decode(parts[0], "UTF-8") to URLDecoder.decode(parts[1], "UTF-8") else null
        }.toMap()
        val o1Tok = parsed["oauth_token"] ?: return GarminLoginState(false, "Missing oauth_token in response.")
        val o1Sec = parsed["oauth_token_secret"] ?: return GarminLoginState(false, "Missing oauth_token_secret.")

        oauth1 = JSONObject()
            .put("oauth_token", o1Tok)
            .put("oauth_token_secret", o1Sec)
            .put("mfa_token", parsed["mfa_token"] ?: "")
            .put("domain", domain)
            .put("user_email", email)

        refreshOAuth2(ck, cs)
        saveTokens()
        resolveWatchProfile(forceRefresh = true)
        return GarminLoginState(true, "Logged in to Garmin Connect as $email")
    }

    private fun refreshOAuth2(ckIn: String? = null, csIn: String? = null) {
        val o1 = oauth1 ?: throw RuntimeException("No OAuth1 token")
        val (ck, cs) = if (ckIn != null && csIn != null) ckIn to csIn else getConsumerCredentials()
        val exchangeUrl = "https://connectapi.$domain/oauth-service/oauth/exchange/user/2.0"
        val bodyParams = mutableMapOf<String, String>()
        val mfaTok = o1.optString("mfa_token", "")
        if (mfaTok.isNotEmpty()) bodyParams["mfa_token"] = mfaTok
        val authHdr = signOAuth1Header(
            "POST", exchangeUrl, emptyMap(), bodyParams, ck, cs,
            token = o1.getString("oauth_token"),
            tokenSecret = o1.getString("oauth_token_secret"),
        )
        val fb = FormBody.Builder()
        for ((k, v) in bodyParams) fb.add(k, v)
        val req = Request.Builder().url(exchangeUrl).post(fb.build())
            .header("Authorization", authHdr)
            .header("User-Agent", UA_MOBILE)
            .build()
        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("OAuth2 refresh HTTP ${resp.code}")
            val data = JSONObject(resp.body!!.string())
            val now = System.currentTimeMillis() / 1000L
            data.put("expires_at", now + data.optLong("expires_in", 3600L))
            oauth2 = data
            saveTokens()
        }
    }

    private fun ensureValidAccessToken(): String {
        if (!isAuthenticated) throw RuntimeException("Not logged into Garmin Connect")
        val now = System.currentTimeMillis() / 1000L
        val cur = oauth2
        if (cur == null || !cur.has("access_token") || cur.optLong("expires_at", 0L) <= now + 60L) {
            refreshOAuth2()
        }
        return oauth2!!.getString("access_token")
    }

    fun resolveWatchProfile(preferredQuery: String = "VENU", forceRefresh: Boolean = false): GarminDeviceProfile {
        if (!isAuthenticated) return deviceProfile
        if (deviceProfile.partNumber.isNotEmpty() && !forceRefresh) return deviceProfile
        runCatching {
            val token = ensureValidAccessToken()
            val endpoints = listOf(
                "https://connectapi.$domain/device-service/deviceservice/user-devices",
                "https://connectapi.$domain/device-service/deviceregistration/devices",
            )
            val candidates = mutableListOf<JSONObject>()
            for (url in endpoints) {
                runCatching {
                    val req = Request.Builder().url(url)
                        .header("Authorization", "Bearer $token")
                        .header("User-Agent", UA_MOBILE)
                        .header("NK", "NT").build()
                    http.newCall(req).execute().use { r ->
                        if (r.isSuccessful) {
                            val arr = JSONArray(r.body!!.string())
                            for (i in 0 until arr.length()) {
                                arr.optJSONObject(i)?.let { candidates.add(it) }
                            }
                        }
                    }
                }
            }
            val qUp = preferredQuery.trim().uppercase()
            var chosen = candidates.firstOrNull { dev ->
                val disp = (dev.optString("productDisplayName").ifBlank { dev.optString("displayName") }).uppercase()
                qUp.isNotEmpty() && qUp in disp
            } ?: candidates.firstOrNull()
            if (chosen != null) {
                val disp = chosen.optString("productDisplayName").ifBlank { chosen.optString("displayName", "Venu 4 - 45mm") }
                var part = chosen.optString("partNumber", "")
                var prodId = deviceProfile.productId
                val mPart = Regex("""006-B([0-9A-Fa-f]{4})-""").find(part.ifBlank { chosen.toString() })
                if (mPart != null) {
                    val code = mPart.groupValues[1]
                    prodId = code.toIntOrNull(10) ?: code.toInt(16)
                    if (part.isBlank()) part = "006-B$code-00"
                }
                val fwStr = chosen.optString("currentFirmwareVersion").ifBlank { chosen.optString("firmwareVersion") }
                val mFw = Regex("""(\d+)\.(\d+)""").find(fwStr)
                val swVer = if (mFw != null) {
                    mFw.groupValues[1].toInt() * 100 + mFw.groupValues[2].toInt()
                } else deviceProfile.softwareVersion
                deviceProfile = GarminDeviceProfile(disp, prodId, FitConstants.UPLOAD_DEVICE_SERIAL, swVer, part)
                saveCachedDeviceProfile()
            }
        }
        return deviceProfile
    }

    private fun setActivityName(actId: String, name: String) {
        if (actId.isBlank() || !actId.all { it.isDigit() }) return
        runCatching {
            val token = ensureValidAccessToken()
            val body = JSONObject().put("activityId", actId.toLong()).put("activityName", name)
                .toString().toRequestBody("application/json; charset=utf-8".toMediaType())
            val req = Request.Builder()
                .url("https://connectapi.$domain/activity-service/activity/$actId")
                .put(body)
                .header("Authorization", "Bearer $token")
                .header("User-Agent", UA_MOBILE)
                .header("NK", "NT")
                .build()
            http.newCall(req).execute().close()
        }
    }

    private fun findRecentActivityId(expectedStartUnixTs: Double?): String? {
        return runCatching {
            val token = ensureValidAccessToken()
            val fmt = SimpleDateFormat("yyyy-MM-dd", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }
            val url = if (expectedStartUnixTs != null && expectedStartUnixTs > 0) {
                val d0 = fmt.format(Date(((expectedStartUnixTs - 86400) * 1000).toLong()))
                val d1 = fmt.format(Date(((expectedStartUnixTs + 86400) * 1000).toLong()))
                "https://connectapi.$domain/activitylist-service/activities/search/activities?startDate=$d0&endDate=$d1&limit=25"
            } else {
                "https://connectapi.$domain/activitylist-service/activities/search/activities?limit=3"
            }
            repeat(5) {
                Thread.sleep(1500L)
                val req = Request.Builder().url(url)
                    .header("Authorization", "Bearer $token")
                    .header("User-Agent", UA_MOBILE)
                    .header("NK", "NT").build()
                http.newCall(req).execute().use { r ->
                    if (r.isSuccessful) {
                        val arr = JSONArray(r.body!!.string())
                        if (expectedStartUnixTs != null && expectedStartUnixTs > 0) {
                            for (i in 0 until arr.length()) {
                                val act = arr.optJSONObject(i) ?: continue
                                val id = act.optLong("activityId", 0L)
                                if (id == 0L) continue
                                if (act.has("beginTimestamp")) {
                                    val bTs = act.optDouble("beginTimestamp", 0.0) / 1000.0
                                    if (abs(bTs - expectedStartUnixTs) <= 300.0) return@runCatching id.toString()
                                }
                            }
                        } else if (arr.length() > 0) {
                            val id = arr.optJSONObject(0)?.optLong("activityId", 0L) ?: 0L
                            if (id != 0L) return@runCatching id.toString()
                        }
                    }
                }
            }
            null
        }.getOrNull()
    }

    fun uploadFitFile(
        fitFile: File,
        activityName: String = "Virtual Ride",
        expectedStartUnixTs: Double? = null,
    ): GarminUploadResult {
        if (!fitFile.isFile) return GarminUploadResult(false, "FIT file not found: ${fitFile.name}")
        if (!isAuthenticated) return GarminUploadResult(false, "Saved locally (Sign in to Garmin Connect in Devices tab)")
        return try {
            val token = ensureValidAccessToken()
            val body = MultipartBody.Builder().setType(MultipartBody.FORM)
                .addFormDataPart("file", fitFile.name, fitFile.asRequestBody("application/octet-stream".toMediaType()))
                .build()
            val req = Request.Builder()
                .url("https://connectapi.$domain/upload-service/upload/.fit")
                .post(body)
                .header("Authorization", "Bearer $token")
                .header("User-Agent", UA_MOBILE)
                .header("NK", "NT")
                .build()
            http.newCall(req).execute().use { resp ->
                val txt = resp.body?.string() ?: ""
                when (resp.code) {
                    200, 201, 202 -> {
                        var actId: String? = runCatching {
                            JSONObject(txt).optJSONObject("detailedImportResult")
                                ?.optJSONArray("successes")?.optJSONObject(0)
                                ?.optString("internalId")?.takeIf { it.isNotBlank() }
                        }.getOrNull()
                        if (actId == null) actId = findRecentActivityId(expectedStartUnixTs)
                        if (actId != null && activityName.isNotBlank()) setActivityName(actId, activityName)
                        GarminUploadResult(true, "Synced '$activityName' to Garmin Connect!", actId)
                    }
                    409 -> {
                        val dupId = runCatching {
                            JSONObject(txt).optJSONObject("detailedImportResult")
                                ?.optJSONArray("failures")?.optJSONObject(0)
                                ?.optString("internalId")?.takeIf { it.isNotBlank() }
                        }.getOrNull()
                        GarminUploadResult(true, "Already on Garmin Connect (${fitFile.name})", dupId, isDuplicate = true)
                    }
                    else -> GarminUploadResult(false, "Garmin upload HTTP ${resp.code}: ${txt.take(100)}")
                }
            }
        } catch (e: Exception) {
            GarminUploadResult(false, "Garmin upload failed: ${e.message}")
        }
    }
}

package com.anythingtogarmin.app.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Binder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import com.anythingtogarmin.app.MainActivity
import com.anythingtogarmin.app.domain.RideState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class WorkoutForegroundService : Service() {
    companion object {
        private const val CHANNEL_ID = "anything_to_garmin_workout"
        private const val NOTIF_ID = 1001
        const val ACTION_TOGGLE_PAUSE = "com.anythingtogarmin.app.TOGGLE_PAUSE"
        const val ACTION_STOP_SAVE = "com.anythingtogarmin.app.STOP_SAVE"

        @Volatile
        var sharedController: WorkoutController? = null
            private set

        fun getOrCreateController(context: Context): WorkoutController {
            return sharedController ?: synchronized(this) {
                sharedController ?: WorkoutController(context.applicationContext).also {
                    it.startEngine()
                    sharedController = it
                }
            }
        }
    }

    inner class LocalBinder : Binder() {
        fun getController(): WorkoutController = controller
    }

    private val binder = LocalBinder()
    private lateinit var controller: WorkoutController
    private var wakeLock: PowerManager.WakeLock? = null
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var notifJob: Job? = null

    override fun onCreate() {
        super.onCreate()
        controller = getOrCreateController(this)
        createNotificationChannel()
        controller.onRideStateChanged = { state ->
            updateWakeLock(state == RideState.RIDING)
        }
        val notif = buildNotification(controller.uiState.value)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        } else {
            startForeground(NOTIF_ID, notif)
        }
        notifJob = serviceScope.launch {
            while (isActive) {
                val nm = getSystemService(NotificationManager::class.java)
                nm?.notify(NOTIF_ID, buildNotification(controller.uiState.value))
                delay(2000L)
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_TOGGLE_PAUSE -> {
                val s = controller.uiState.value.rideState
                if (s == RideState.RIDING) controller.pause() else controller.startOrResume()
            }
            ACTION_STOP_SAVE -> {
                serviceScope.launch { controller.stopAndSave(uploadToGarmin = true) }
            }
        }
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onTaskRemoved(rootIntent: Intent?) {
        // Keep running if actively recording; if idle, shut down cleanly
        if (controller.uiState.value.rideState !in listOf(RideState.RIDING, RideState.PAUSED)) {
            stopSelf()
        }
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        notifJob?.cancel()
        updateWakeLock(false)
        serviceScope.cancel()
        controller.shutdown()
        sharedController = null
        super.onDestroy()
    }

    private fun updateWakeLock(active: Boolean) {
        if (active) {
            if (wakeLock == null) {
                val pm = getSystemService(PowerManager::class.java)
                wakeLock = pm?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AnythingToGarmin::Workout")
            }
            if (wakeLock?.isHeld != true) wakeLock?.acquire(4 * 60 * 60 * 1000L)
        } else {
            if (wakeLock?.isHeld == true) wakeLock?.release()
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "Active Workout & BLE Telemetry",
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = "Keeps BLE bike/treadmill/rower and Garmin Watch HR connected"
            }
            getSystemService(NotificationManager::class.java)?.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(s: WorkoutUiSnapshot): Notification {
        val openIntent = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java).apply { flags = Intent.FLAG_ACTIVITY_SINGLE_TOP },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val pauseIntent = PendingIntent.getService(
            this, 1,
            Intent(this, WorkoutForegroundService::class.java).apply { action = ACTION_TOGGLE_PAUSE },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val stopIntent = PendingIntent.getService(
            this, 2,
            Intent(this, WorkoutForegroundService::class.java).apply { action = ACTION_STOP_SAVE },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val stateLabel = when {
            s.rideState == RideState.RIDING -> "Recording"
            s.autoPaused -> "Auto-Paused"
            s.rideState == RideState.PAUSED -> "Paused"
            else -> "Ready"
        }
        val title = "${s.activityMode.label} · $stateLabel"
        val hrPart = s.hrBpm?.let { " · $it bpm" } ?: ""
        val text = "${"%.1f".format(s.speedKmh)} km/h · ${s.power3sW}W$hrPart · ${"%.2f".format(s.distanceM / 1000.0)} km"

        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(openIntent)
            .setOngoing(s.rideState in listOf(RideState.RIDING, RideState.PAUSED))
            .setSilent(true)

        if (s.rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
            val pauseLbl = if (s.rideState == RideState.RIDING) "Pause" else "Resume"
            builder.addAction(0, pauseLbl, pauseIntent)
            builder.addAction(0, "Stop & Garmin", stopIntent)
        }
        return builder.build()
    }
}

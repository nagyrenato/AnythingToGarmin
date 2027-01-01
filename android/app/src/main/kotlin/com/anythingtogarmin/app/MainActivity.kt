package com.anythingtogarmin.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.KeyEvent
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.lifecycleScope
import com.anythingtogarmin.app.domain.ActivityMode
import com.anythingtogarmin.app.domain.RideState
import com.anythingtogarmin.app.service.WorkoutController
import com.anythingtogarmin.app.service.WorkoutForegroundService
import com.anythingtogarmin.app.ui.AnythingToGarminApp
import com.anythingtogarmin.app.ui.theme.AnythingToGarminTheme
import kotlinx.coroutines.launch
import java.io.File

class MainActivity : ComponentActivity() {
    private lateinit var controller: WorkoutController
    private var externalToast by mutableStateOf<String?>(null)

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        if (results.values.any { it }) {
            controller.ble.triggerScan()
        }
    }

    private val gpxPickerLauncher = registerForActivityResult(
        ActivityResultContracts.OpenDocument()
    ) { uri: Uri? ->
        if (uri != null) {
            lifecycleScope.launch {
                try {
                    val text = contentResolver.openInputStream(uri)?.bufferedReader()?.use { it.readText() } ?: ""
                    val name = uri.lastPathSegment?.substringAfterLast('/')?.substringBeforeLast('.') ?: "Imported GPX"
                    val res = controller.importGpxText(text, name)
                    res.onSuccess {
                        externalToast = "Imported ${it.name} (${"%.1f".format(it.totalDistanceM / 1000.0)} km)"
                    }.onFailure {
                        externalToast = "GPX error: ${it.message}"
                    }
                } catch (e: Exception) {
                    externalToast = "GPX read failed: ${e.message}"
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        enterImmersiveLandscape()

        // Start foreground service so BLE + recording stay alive across screen-off / app switch
        val svcIntent = Intent(this, WorkoutForegroundService::class.java)
        ContextCompat.startForegroundService(this, svcIntent)
        controller = WorkoutForegroundService.getOrCreateController(this)

        requestNeededPermissions()

        setContent {
            val state by controller.uiState.collectAsState()
            // Keep Pixel 9 Pro XL display awake automatically while actively riding/walking/rowing
            LaunchedEffect(state.rideState) {
                if (state.rideState == RideState.RIDING) {
                    window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
            }
            AnythingToGarminTheme(darkTheme = true) {
                AnythingToGarminApp(
                    controller = controller,
                    externalToast = externalToast,
                    onClearExternalToast = { externalToast = null },
                    onImportGpxClick = { gpxPickerLauncher.launch(arrayOf("*/*")) },
                    onShareFitFile = ::shareFitFile,
                    onRequestPermissions = ::requestNeededPermissions,
                )
            }
        }
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent?): Boolean {
        val mode = controller.uiState.value.activityMode
        when (keyCode) {
            KeyEvent.KEYCODE_VOLUME_UP -> {
                if (mode == ActivityMode.BIKE) {
                    val lvl = controller.adjustResistanceOffset(+1)
                    externalToast = "Resistance Lvl $lvl"
                    return true
                } else if (mode == ActivityMode.WALK) {
                    val spd = controller.adjustWalkSpeed(+0.1)
                    externalToast = "Speed ${"%.1f".format(spd)} km/h"
                    return true
                } else if (mode == ActivityMode.ROW && controller.uiState.value.settings.rowAutoResistance) {
                    controller.adjustRowResistance(+1)?.let { externalToast = "Rower Lvl $it" }
                    return true
                }
            }
            KeyEvent.KEYCODE_VOLUME_DOWN -> {
                if (mode == ActivityMode.BIKE) {
                    val lvl = controller.adjustResistanceOffset(-1)
                    externalToast = "Resistance Lvl $lvl"
                    return true
                } else if (mode == ActivityMode.WALK) {
                    val spd = controller.adjustWalkSpeed(-0.1)
                    externalToast = "Speed ${"%.1f".format(spd)} km/h"
                    return true
                } else if (mode == ActivityMode.ROW && controller.uiState.value.settings.rowAutoResistance) {
                    controller.adjustRowResistance(-1)?.let { externalToast = "Rower Lvl $it" }
                    return true
                }
            }
        }
        return super.onKeyDown(keyCode, event)
    }

    private fun enterImmersiveLandscape() {
        val insets = WindowCompat.getInsetsController(window, window.decorView)
        insets.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        insets.hide(WindowInsetsCompat.Type.statusBars())
    }

    private fun requestNeededPermissions() {
        val perms = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            perms.add(Manifest.permission.BLUETOOTH_SCAN)
            perms.add(Manifest.permission.BLUETOOTH_CONNECT)
        } else {
            perms.add(Manifest.permission.ACCESS_FINE_LOCATION)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            perms.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        val missing = perms.filter { ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) permissionLauncher.launch(missing.toTypedArray())
    }

    private fun shareFitFile(file: File) {
        if (!file.isFile) return
        val uri = FileProvider.getUriForFile(this, "${packageName}.fileprovider", file)
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = "application/octet-stream"
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(intent, "Share ${file.name}"))
    }
}

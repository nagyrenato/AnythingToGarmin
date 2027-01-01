package com.anythingtogarmin.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.anythingtogarmin.app.domain.ActivityMode
import com.anythingtogarmin.app.domain.RideState
import com.anythingtogarmin.app.service.PendingRecoveryInfo
import com.anythingtogarmin.app.service.PostRideSummary
import com.anythingtogarmin.app.service.WorkoutController
import com.anythingtogarmin.app.service.WorkoutUiSnapshot
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.File
import kotlin.math.roundToInt

private data class ZoneInfo(val code: String, val color: Color, val hex: String)

private fun powerZone(watts: Int, ftp: Int): ZoneInfo? {
    if (watts <= 0 || ftp <= 0) return null
    val pct = (watts.toDouble() / ftp) * 100.0
    return when {
        pct < 55 -> ZoneInfo("Z1", Color(0xFF94A3B8), "#94a3b8")
        pct <= 75 -> ZoneInfo("Z2", Color(0xFF38BDF8), "#38bdf8")
        pct <= 90 -> ZoneInfo("Z3", Color(0xFF22C55E), "#22c55e")
        pct <= 105 -> ZoneInfo("Z4", Color(0xFFF59E0B), "#f59e0b")
        pct <= 120 -> ZoneInfo("Z5", Color(0xFFF97316), "#f97316")
        pct <= 150 -> ZoneInfo("Z6", Color(0xFFEF4444), "#ef4444")
        else -> ZoneInfo("Z7", Color(0xFFE879F9), "#e879f9")
    }
}

private fun hrZone(bpm: Int?, maxHr: Int): ZoneInfo? {
    if (bpm == null || bpm < 35 || maxHr <= 0) return null
    val pct = (bpm.toDouble() / maxHr) * 100.0
    return when {
        pct < 60 -> ZoneInfo("Z1", Color(0xFF94A3B8), "#94a3b8")
        pct < 70 -> ZoneInfo("Z2", Color(0xFF38BDF8), "#38bdf8")
        pct < 80 -> ZoneInfo("Z3", Color(0xFF22C55E), "#22c55e")
        pct < 90 -> ZoneInfo("Z4", Color(0xFFF97316), "#f97316")
        else -> ZoneInfo("Z5", Color(0xFFEF4444), "#ef4444")
    }
}

@Composable
fun AnythingToGarminApp(
    controller: WorkoutController,
    externalToast: String?,
    onClearExternalToast: () -> Unit,
    onImportGpxClick: () -> Unit,
    onShareFitFile: (File) -> Unit,
    onRequestPermissions: () -> Unit,
) {
    val state by controller.uiState.collectAsState()
    val scope = rememberCoroutineScope()

    var drawerOpen by remember { mutableStateOf(false) }
    var drawerTab by remember { mutableStateOf(DrawerTab.ROUTE) }
    var cameraMode by remember { mutableStateOf(CameraMode.FOLLOW_2D) }
    var powerSmooth by remember { mutableStateOf("3s") } // "3s" | "10s" | "1s"
    var chartWindowSec by remember { mutableIntStateOf(300) }
    var buildMode by remember { mutableStateOf("p2p") }
    var waypoints by remember { mutableStateOf<List<Pair<Double, Double>>>(emptyList()) }
    var distStart by remember { mutableStateOf<Pair<Double, Double>?>(null) }
    var mapCenter by remember { mutableStateOf(46.2530 to 20.1414) }
    var flyToTarget by remember { mutableStateOf<Pair<Double, Double>?>(null) }
    var toastMsg by remember { mutableStateOf<String?>(null) }
    var showStopDialog by remember { mutableStateOf(false) }

    fun showToast(msg: String) {
        toastMsg = msg
    }

    fun requestStopDialog() {
        if (state.rideState == RideState.RIDING || state.rideState == RideState.PAUSED) {
            showStopDialog = true
        } else {
            showToast("No active workout")
        }
    }

    LaunchedEffect(externalToast) {
        if (!externalToast.isNullOrBlank()) {
            toastMsg = externalToast
            onClearExternalToast()
        }
    }

    LaunchedEffect(toastMsg) {
        if (toastMsg != null) {
            delay(3200L)
            toastMsg = null
        }
    }

    val dispPower = when (powerSmooth) {
        "10s" -> state.power10sW
        "1s" -> state.powerWatts
        else -> state.power3sW
    }
    val pZone = powerZone(dispPower, state.settings.ftpWatts)
    val hZone = hrZone(state.hrBpm, state.settings.maxHrBpm)

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF0B0F17))
            .safeDrawingPadding(),
    ) {
        val isBikeRoute = state.activityMode == ActivityMode.BIKE && state.bikeSubmode != "workout"
        val isBikeWorkout = state.activityMode == ActivityMode.BIKE && state.bikeSubmode == "workout"
        val isRowWorkout = state.activityMode == ActivityMode.ROW && state.rowSubmode == "workout"
        // 1. Primary Canvas: Full-bleed MapLibre 2D Map (Bike Route) or Dashboard (Workout / Walk / Row)
        if (isBikeRoute) {
            BikeMapView(
                modifier = Modifier.fillMaxSize(),
                route = state.route,
                lat = state.lat,
                lon = state.lon,
                bearingDeg = state.bearingDeg,
                rideState = state.rideState,
                cameraMode = cameraMode,
                riderGlowHex = pZone?.hex ?: "#38bdf8",
                waypoints = if (buildMode == "p2p") waypoints else listOfNotNull(distStart),
                flyToTarget = flyToTarget,
                onMapTap = { la, lo ->
                    if (drawerOpen && drawerTab == DrawerTab.ROUTE) {
                        if (buildMode == "p2p") {
                            waypoints = waypoints + (la to lo)
                        } else {
                            distStart = la to lo
                            showToast("Start set: ${"%.4f".format(la)}, ${"%.4f".format(lo)}")
                        }
                    }
                },
                onMapCenterChanged = { la, lo -> mapCenter = la to lo },
            )
        } else if (isBikeWorkout || isRowWorkout) {
            StructuredWorkoutDashboard(
                state = state,
                controller = controller,
                isRow = isRowWorkout,
                dispPower = if (isRowWorkout) state.powerWatts else dispPower,
                pZone = pZone,
                hZone = hZone,
                onStartPause = {
                    if (state.rideState == RideState.RIDING) controller.pause()
                    else {
                        val err = controller.startOrResume()
                        if (err != null) showToast(err) else drawerOpen = false
                    }
                },
                onSkipBlock = {
                    val msg = if (isRowWorkout) controller.skipRowWorkoutStep() else controller.skipWorkoutStep()
                    msg?.let(::showToast)
                },
                onStopSave = { requestStopDialog() },
            )
        } else {
            IndoorDashboard(
                state = state,
                controller = controller,
                pZone = pZone,
                hZone = hZone,
                chartWindowSec = chartWindowSec,
                onChartWindowChange = { chartWindowSec = it },
                onStartPause = {
                    if (state.rideState == RideState.RIDING) controller.pause()
                    else controller.startOrResume()?.let(::showToast)
                },
                onStopSave = { requestStopDialog() },
            )
        }

        // 2. Top Glass HUD Bar (Landscape-optimized single strip for Pixel 9 Pro XL)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .align(Alignment.TopCenter)
                .padding(horizontal = 10.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            // Mode Switcher
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(99.dp))
                    .background(Color(0xCC0D121C))
                    .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(99.dp))
                    .padding(3.dp),
                horizontalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                for (m in ActivityMode.entries) {
                    val active = state.activityMode == m
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(99.dp))
                            .background(if (active) Color(0xFF0284C7) else Color.Transparent)
                            .clickable {
                                val err = controller.setActivityMode(m)
                                if (err != null) showToast(err)
                                else if (m != ActivityMode.BIKE && drawerTab == DrawerTab.ROUTE) drawerTab = DrawerTab.DEVICES
                            }
                            .padding(horizontal = 11.dp, vertical = 5.dp),
                    ) {
                        Text(m.label, color = if (active) Color.White else Color(0xFF94A3B8), fontSize = 12.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }

            // Bike Compact Telemetry Strip (only on map/route view)
            if (isBikeRoute) {
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .background(Color(0xCC0D121C))
                        .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(12.dp))
                        .padding(horizontal = 8.dp, vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    HudMetric("SPD", "${"%.1f".format(state.speedKmh)}", "km/h")
                    HudMetric(
                        label = "PWR $powerSmooth",
                        value = "$dispPower",
                        unit = "W",
                        valueColor = pZone?.color ?: Color.White,
                        badge = pZone?.code,
                        badgeColor = pZone?.color,
                        sub = "${"%.2f".format(state.wPerKg)} W/kg · Avg ${state.avgPowerW}W",
                        onClick = {
                            powerSmooth = when (powerSmooth) { "3s" -> "10s"; "10s" -> "1s"; else -> "3s" }
                            showToast("Power display: $powerSmooth")
                        },
                    )
                    val intensityFactor = state.intensityFactor
                    val tssVal = state.tss
                    HudMetric(
                        label = "NP/TSS",
                        value = state.npWatts?.toString() ?: "--",
                        unit = "W",
                        sub = if (intensityFactor != null && tssVal != null) {
                            "IF ${"%.2f".format(intensityFactor)} · TSS ${tssVal.roundToInt()}"
                        } else "IF -- · TSS --",
                    )
                    HudMetric("CAD", "${state.cadenceRpm}", "rpm")
                    HudMetric(
                        label = "HR",
                        value = state.hrBpm?.toString() ?: "--",
                        unit = "bpm",
                        valueColor = hZone?.color ?: Color.White,
                        badge = hZone?.code,
                        badgeColor = hZone?.color,
                    )
                    HudMetric(
                        label = "GRD",
                        value = "${if (state.gradePct >= 0) "+" else ""}${"%.1f".format(state.gradePct)}%",
                        valueColor = gradeComposeColor(state.gradePct),
                    )
                    // Inline Resistance control
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("RES", color = Color(0xFF94A3B8), fontSize = 9.sp, fontWeight = FontWeight.Bold)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            ResStepBtn("−") { controller.adjustResistanceOffset(-1) }
                            val rTxt = if (state.manualOffset != 0) "${state.targetLevel}(${if (state.manualOffset > 0) "+" else ""}${state.manualOffset})" else "${state.targetLevel}"
                            Text(rTxt, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                            ResStepBtn("+") { controller.adjustResistanceOffset(1) }
                        }
                    }
                    HudMetric("DIST", "${"%.2f".format(state.distanceM / 1000.0)}", "km")
                    HudMetric("TIME", formatTime(state.timerS))
                    HudMetric("KCAL", "${state.caloriesKcal}")
                }
            }

            // Right Status Pills
            Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
                StatusPill(
                    label = if (state.equipmentConnected) state.equipmentName.take(10) else state.activityMode.label,
                    dotColor = if (state.equipmentConnected) Color(0xFF22C55E) else Color(0xFFF59E0B),
                ) {
                    drawerTab = DrawerTab.DEVICES; drawerOpen = true
                    onRequestPermissions()
                }
                StatusPill(
                    label = state.hrBpm?.let { "$it" } ?: "HR",
                    dotColor = if (state.hrConnected && state.hrBpm != null) Color(0xFFEF4444) else if (state.hrConnected) Color(0xFF22C55E) else Color(0xFFF59E0B),
                ) {
                    drawerTab = DrawerTab.DEVICES; drawerOpen = true
                    onRequestPermissions()
                }
                StatusPill(
                    label = if (state.unsyncedCount > 0) "Garmin (${state.unsyncedCount})" else "Garmin",
                    dotColor = if (state.garminAuthenticated) Color(0xFF22C55E) else Color(0xFFF59E0B),
                ) {
                    drawerTab = DrawerTab.HISTORY; drawerOpen = true
                    controller.refreshHistory()
                }
                if (state.rideState == RideState.RIDING) {
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(99.dp))
                            .background(Color(0xCC0D121C))
                            .border(1.dp, Color(0x7322C55E), RoundedCornerShape(99.dp))
                            .padding(horizontal = 8.dp, vertical = 5.dp),
                    ) {
                        Text("☀", color = Color(0xFFBBF7D0), fontSize = 11.sp)
                    }
                }
                StatusPill("☰ Setup", null) {
                    if (state.activityMode != ActivityMode.BIKE && drawerTab == DrawerTab.ROUTE) drawerTab = DrawerTab.DEVICES
                    drawerOpen = !drawerOpen
                }
            }
        }

        // 3. Bottom Bike Elevation + 500m Radar + Ride Controls (only on map/route view)
        if (isBikeRoute) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .align(Alignment.BottomCenter)
                    .padding(horizontal = 10.dp, vertical = 8.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(Color(0xCC0D121C))
                    .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(12.dp))
                    .padding(horizontal = 10.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                ElevationProfileStrip(
                    route = state.route,
                    currentDistM = state.routeDistM,
                    elevNowM = state.elevM,
                    settings = state.settings,
                    riderProfile = state.riderProfile,
                    rideState = state.rideState,
                    timerS = state.timerS,
                    avgPowerW = state.avgPowerW,
                    modifier = Modifier.weight(1f).height(46.dp),
                )
                UpcomingSlopeRadar(
                    route = state.route,
                    currentDistM = state.routeDistM,
                    curGradePct = state.gradePct,
                    curTargetLevel = state.targetLevel,
                    settings = state.settings,
                    manualOffset = state.manualOffset,
                    modifier = Modifier.width(195.dp).height(46.dp),
                )
                val spLabel = when {
                    state.rideState == RideState.RIDING -> "⏸ Pause"
                    state.rideState == RideState.PAUSED && state.autoPaused -> "⏸ Auto"
                    state.rideState == RideState.PAUSED -> "▶ Resume"
                    else -> "▶ Start"
                }
                ActionBtn(spLabel, primary = true) {
                    if (state.rideState == RideState.RIDING) controller.pause()
                    else {
                        val err = controller.startOrResume()
                        if (err != null) showToast(err) else drawerOpen = false
                    }
                }
                ActionBtn("■ Stop", danger = true) { requestStopDialog() }
                ActionBtn(cameraMode.label) { cameraMode = cameraMode.next() }
            }
        }

        // 4. Slide-over Left Setup Drawer
        if (drawerOpen) {
            SetupDrawer(
                state = state,
                controller = controller,
                activeTab = drawerTab,
                onSelectTab = { drawerTab = it },
                buildMode = buildMode,
                onBuildModeChange = { buildMode = it },
                waypoints = waypoints,
                onUndoWaypoint = { if (waypoints.isNotEmpty()) waypoints = waypoints.dropLast(1) },
                onClearWaypoints = { waypoints = emptyList() },
                distStart = distStart,
                mapCenter = mapCenter,
                onFlyTo = { la, lo -> distStart = la to lo; flyToTarget = la to lo },
                onImportGpxClick = onImportGpxClick,
                onShareFitFile = onShareFitFile,
                onToast = ::showToast,
                onClose = { drawerOpen = false },
                modifier = Modifier
                    .align(Alignment.CenterStart)
                    .padding(start = 10.dp, top = 56.dp, bottom = if (state.activityMode == ActivityMode.BIKE) 68.dp else 10.dp),
            )
        }

        // 5. Toast Banner
        toastMsg?.let { msg ->
            Box(
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .padding(top = 56.dp, end = 12.dp)
                    .clip(RoundedCornerShape(9.dp))
                    .background(Color(0xEB0D121C))
                    .border(1.dp, Color(0xFF38BDF8).copy(alpha = 0.5f), RoundedCornerShape(9.dp))
                    .padding(horizontal = 12.dp, vertical = 8.dp),
            ) {
                Text(msg, color = Color.White, fontSize = 12.sp)
            }
        }

        // 6. Finish Workout Dialog (Upload / Save Locally / Discard)
        if (showStopDialog) {
            FinishWorkoutDialog(
                state = state,
                onSaveAndUpload = {
                    showStopDialog = false
                    scope.launch {
                        showToast("Saving .FIT & uploading to Garmin...")
                        if (controller.stopAndSave(uploadToGarmin = true) == null) showToast("No active workout")
                    }
                },
                onSaveLocally = {
                    showStopDialog = false
                    scope.launch {
                        showToast("Saving .FIT locally (no upload)...")
                        if (controller.stopAndSave(uploadToGarmin = false) == null) showToast("No active workout")
                    }
                },
                onDiscard = {
                    showStopDialog = false
                    if (controller.discardWorkout()) showToast("Workout discarded (not saved)")
                    else showToast("No active workout")
                },
                onDismiss = { showStopDialog = false },
            )
        }

        // 7. Post-Ride Summary Dialog
        state.postRideSummary?.let { summary ->
            PostRideSummaryDialog(
                summary = summary,
                onRetryUpload = {
                    scope.launch {
                        val (_, msg) = controller.uploadActivityFile(summary.fitFilename)
                        showToast(msg)
                    }
                },
                onDismiss = { controller.dismissSummary() },
            )
        }

        // 8. Interrupted Workout Recovery Dialog (after phone freeze / crash / reboot)
        state.pendingRecovery?.let { rec ->
            PendingRecoveryDialog(
                info = rec,
                onResume = {
                    val err = controller.resumeRecoveredWorkout()
                    if (err != null) showToast(err)
                    else {
                        drawerOpen = false
                        showToast("Workout resumed (paused) — pedal or tap ▶ Resume")
                    }
                },
                onSaveToHistory = {
                    val msg = controller.finalizeRecoveredWorkoutToHistory()
                    showToast(msg)
                    drawerTab = DrawerTab.HISTORY
                    drawerOpen = true
                },
                onDiscard = {
                    controller.discardRecoveredWorkout()
                    showToast("Interrupted workout discarded")
                },
            )
        }
    }
}

@Composable
private fun StructuredWorkoutDashboard(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    isRow: Boolean = false,
    dispPower: Int,
    pZone: ZoneInfo?,
    hZone: ZoneInfo?,
    onStartPause: () -> Unit,
    onSkipBlock: () -> Unit,
    onStopSave: () -> Unit,
) {
    val ws = if (isRow) state.activeRowWorkoutState else state.activeWorkoutState
    val chartWo = if (isRow) state.rowStructuredWorkout else state.structuredWorkout
    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(Brush.verticalGradient(listOf(Color(0xFF111C30), Color(0xFF090D14))))
            .padding(start = 14.dp, end = 14.dp, top = 54.dp, bottom = 10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            DashCard(
                label = if (ws == null) "CURRENT BLOCK" else if (ws.completed) "COMPLETE" else "BLOCK ${ws.stepIdx + 1}/${ws.stepCount}",
                big = if (ws == null) "--:--" else if (ws.completed) "DONE" else formatTime(ws.stepRemainingS),
                sub = ws?.stepName ?: "Open Setup → Workout",
                modifier = Modifier.weight(1f),
            )
            val diffTxt = ws?.let {
                if (isRow) {
                    val spl = it.targetSplit500mS?.let { s -> formatTime(s) } ?: "--:--"
                    "Target ${it.targetWatts}W · $spl /500m"
                } else {
                    val d = dispPower - it.targetWatts
                    "Target ${it.targetWatts}W (${if (d >= 0) "+" else ""}${d}W)"
                }
            } ?: "Target -- W"
            DashCard(
                label = "POWER",
                big = "$dispPower W",
                sub = diffTxt,
                modifier = Modifier.weight(1f),
                valueColor = pZone?.color ?: Color.White,
            )
            DashCard(
                label = if (isRow) "STROKE RATE" else "CADENCE",
                big = if (isRow) "${state.rowSpm} spm" else "${state.cadenceRpm} rpm",
                sub = ws?.let { "Target ${it.targetCadenceRpm} ${if (isRow) "spm" else "rpm"}" } ?: "Target --",
                modifier = Modifier.weight(1f),
            )
            DashCard(
                label = "GARMIN HR",
                big = "${state.hrBpm ?: "--"} bpm",
                sub = hZone?.code ?: "Venu 4 Broadcast",
                modifier = Modifier.weight(1f),
                valueColor = hZone?.color ?: Color.White,
            )
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            DashCard(
                label = "TIME",
                big = formatTime(state.timerS),
                sub = ws?.let {
                    if (isRow) "Left ${formatTime(it.remainingS)} · ${state.distanceM.roundToInt()} m"
                    else "Left ${formatTime(it.remainingS)} · ${"%.1f".format(state.distanceM / 1000.0)} km"
                } ?: "Active",
                modifier = Modifier.weight(1f),
            )
            Column(
                modifier = Modifier
                    .weight(1f)
                    .clip(RoundedCornerShape(10.dp))
                    .background(Color(0xC8111827))
                    .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(10.dp))
                    .padding(horizontal = 12.dp, vertical = 9.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text("TARGET CALORIES", color = Color(0xFF94A3B8), fontSize = 9.sp, fontWeight = FontWeight.Bold)
                val tgtK = ws?.targetKcal ?: 0
                Text(
                    "${state.caloriesKcal} / ${if (tgtK > 0) tgtK else "--"} kcal",
                    color = Color.White,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                )
                val frac = if (tgtK > 0) (state.caloriesKcal.toFloat() / tgtK).coerceIn(0f, 1f) else 0f
                Box(
                    modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)).background(Color.White.copy(alpha = 0.10f))
                ) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth(frac)
                            .height(6.dp)
                            .background(Brush.horizontalGradient(listOf(Color(0xFF22C55E), Color(0xFF38BDF8))))
                    )
                }
            }
            DashCard(
                label = "NEXT BLOCK",
                big = ws?.nextName ?: "--",
                sub = if (ws != null && ws.nextDurationS > 0) "${ws.nextWatts} W · ${formatTime(ws.nextDurationS.toDouble())}" else "Cool-down & Save",
                modifier = Modifier.weight(1f),
            )
        }

        WorkoutProfileChartCard(
            workout = chartWo,
            elapsedS = ws?.elapsedS ?: 0.0,
            ftpWatts = state.settings.ftpWatts,
            modifier = Modifier.fillMaxWidth().weight(1f),
        )

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .background(Color(0xDB111827))
                .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(12.dp))
                .padding(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                if (isRow) {
                    val rowAuto = state.settings.rowAutoResistance
                    val tgtLvl = ws?.targetLevel ?: state.rowTargetLevel
                    Text(if (rowAuto) "RESISTANCE (EXP.)" else "TARGET LVL (HANDLE)", color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold)
                    if (rowAuto) {
                        ResStepBtn("−") { controller.adjustRowResistance(-1) }
                        val rTxt = if (state.rowManualOffset != 0) "Lvl $tgtLvl (${if (state.rowManualOffset > 0) "+" else ""}${state.rowManualOffset})" else "Lvl $tgtLvl"
                        Text(rTxt, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                        ResStepBtn("+") { controller.adjustRowResistance(1) }
                    } else {
                        Text("Set L$tgtLvl (now ${state.rowLevel ?: "--"})", color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                    }
                } else {
                    Text("RESISTANCE", color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold)
                    ResStepBtn("−") { controller.adjustResistanceOffset(-1) }
                    val rTxt = if (state.manualOffset != 0) "Lvl ${state.targetLevel} (${if (state.manualOffset > 0) "+" else ""}${state.manualOffset})" else "Lvl ${state.targetLevel}"
                    Text(rTxt, color = Color.White, fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                    ResStepBtn("+") { controller.adjustResistanceOffset(1) }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ActionBtn("⏭ Skip") { onSkipBlock() }
                val spLabel = when {
                    state.rideState == RideState.RIDING -> "⏸ Pause"
                    state.rideState == RideState.PAUSED && state.autoPaused -> "⏸ Auto-Paused"
                    state.rideState == RideState.PAUSED -> "▶ Resume"
                    else -> "▶ Start"
                }
                ActionBtn(spLabel, primary = true) { onStartPause() }
                ActionBtn("■ Stop", danger = true) { onStopSave() }
            }
        }
    }
}

@Composable
private fun IndoorDashboard(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    pZone: ZoneInfo?,
    hZone: ZoneInfo?,
    chartWindowSec: Int,
    onChartWindowChange: (Int) -> Unit,
    onStartPause: () -> Unit,
    onStopSave: () -> Unit,
) {
    val isWalk = state.activityMode == ActivityMode.WALK
    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(Brush.verticalGradient(listOf(Color(0xFF111C30), Color(0xFF090D14))))
            .padding(start = 14.dp, end = 14.dp, top = 54.dp, bottom = 10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // Wide 4-column landscape metric grid
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (isWalk) {
                val pace = if (state.speedKmh > 0.4) "Pace ${formatTime(3600.0 / state.speedKmh)} /km" else "Pace --:-- /km"
                DashCard("SPEED", "${"%.1f".format(state.speedKmh)} km/h", pace, Modifier.weight(1f))
                DashCard("INCLINE", "${"%.1f".format(state.walkTargetInclinePct)}%", "↑${state.ascentM.roundToInt()} m climb", Modifier.weight(1f))
                DashCard(
                    "GARMIN HR",
                    "${state.hrBpm ?: "--"} bpm",
                    hZone?.code ?: "Venu 4 Broadcast",
                    Modifier.weight(1f),
                    valueColor = hZone?.color ?: Color.White,
                )
                DashCard(
                    "DISTANCE",
                    "${"%.2f".format(state.distanceM / 1000.0)} km",
                    "Active ${formatTime(state.timerS)}" + if (state.nativeWalkDistActive) " · Console" else "",
                    Modifier.weight(1f),
                )
            } else {
                val fmtSp = { s: Double? -> if (s != null && s in 20.0..600.0) formatTime(s) else "--:--" }
                DashCard("SPLIT / 500M", fmtSp(state.rowSplit500mS), "Avg ${fmtSp(state.rowAvgSplit500mS)} · Best ${fmtSp(state.rowBestSplit500mS)}", Modifier.weight(1f))
                DashCard("POWER", "${state.powerWatts} W", "${"%.1f".format(state.workKj)} kJ", Modifier.weight(1f), valueColor = pZone?.color ?: Color.White)
                DashCard(
                    "STROKE RATE",
                    "${state.rowSpm} spm",
                    "${state.rowStrokes} str · ${"%.1f".format(state.rowDistPerStrokeM)} m/str" + if (state.nativeRowStrokesActive) " · Console" else "",
                    Modifier.weight(1f),
                )
                DashCard("GARMIN HR", "${state.hrBpm ?: "--"} bpm", hZone?.code ?: "Venu 4 Broadcast", Modifier.weight(1f), valueColor = hZone?.color ?: Color.White)
            }
        }

        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (isWalk) {
                DashCard("ELAPSED", formatTime(state.elapsedS), "Active ${formatTime(state.timerS)}", Modifier.weight(1f))
                DashCard("STEPS", "${state.walkSteps}", "${state.walkCadenceSpm} spm" + if (state.nativeWalkStepsActive) " · Console" else "", Modifier.weight(1f))
                DashCard("CALORIES", "${state.caloriesKcal} kcal", "${state.powerWatts} W", Modifier.weight(1f))
            } else {
                DashCard(
                    "DISTANCE",
                    "${state.distanceM.roundToInt()} m",
                    "Active ${formatTime(state.timerS)}" + if (state.nativeRowDistActive) " · Console" else "",
                    Modifier.weight(1f),
                )
                DashCard("ELAPSED", formatTime(state.elapsedS), "Active ${formatTime(state.timerS)}", Modifier.weight(1f))
                val proj = state.rowAvgSplit500mS ?: state.rowSplit500mS
                val projTxt = if (proj != null) "2k ${formatTime(proj * 4)} · 5k ${formatTime(proj * 10)}" else "2k --:-- · 5k --:--"
                DashCard("CALORIES", "${state.caloriesKcal} kcal", projTxt, Modifier.weight(1f))
            }
        }

        // Live Scrolling Chart
        LiveSessionChartCard(
            points = state.chartHistory,
            isWalk = isWalk,
            maxHrBpm = state.settings.maxHrBpm,
            windowSec = chartWindowSec,
            onWindowChange = onChartWindowChange,
            modifier = Modifier.fillMaxWidth().weight(1f),
        )

        // Bottom Control Bar
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .background(Color(0xDB111827))
                .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(12.dp))
                .padding(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (isWalk) {
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("SPEED", color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold)
                    SmallBtn("−0.5") { controller.adjustWalkSpeed(-0.5) }
                    SmallBtn("−0.1") { controller.adjustWalkSpeed(-0.1) }
                    Text("${"%.1f".format(state.walkTargetSpeedKmh)} km/h", color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                    SmallBtn("+0.1") { controller.adjustWalkSpeed(0.1) }
                    SmallBtn("+0.5") { controller.adjustWalkSpeed(0.5) }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("INCLINE", color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold)
                    SmallBtn("−0.5%") { controller.adjustWalkIncline(-0.5) }
                    Text("${"%.1f".format(state.walkTargetInclinePct)}%", color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                    SmallBtn("+0.5%") { controller.adjustWalkIncline(0.5) }
                }
            } else {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    val rowAuto = state.settings.rowAutoResistance
                    Text(if (rowAuto) "ROWER RESISTANCE (EXP.)" else "ROWER RESISTANCE (READ-ONLY)", color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold)
                    if (rowAuto) ResStepBtn("−") { controller.adjustRowResistance(-1) }
                    Text(
                        state.rowLevel?.let { "Lvl $it / ${state.rowMaxLevel}" } ?: "--",
                        color = Color.White, fontSize = 16.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace,
                    )
                    if (rowAuto) ResStepBtn("+") { controller.adjustRowResistance(1) }
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val spLabel = when {
                    state.rideState == RideState.RIDING -> "⏸ Pause"
                    state.rideState == RideState.PAUSED && state.autoPaused -> "⏸ Auto-Paused"
                    state.rideState == RideState.PAUSED -> "▶ Resume"
                    else -> "▶ Start"
                }
                ActionBtn(spLabel, primary = true) { onStartPause() }
                ActionBtn("■ Stop", danger = true) { onStopSave() }
            }
        }
    }
}

@Composable
private fun PendingRecoveryDialog(
    info: PendingRecoveryInfo,
    onResume: () -> Unit,
    onSaveToHistory: () -> Unit,
    onDiscard: () -> Unit,
) {
    val distStr = if (info.activityMode == ActivityMode.ROW) {
        "${info.distanceM.roundToInt()} m"
    } else {
        "${"%.2f".format(info.distanceM / 1000.0)} km"
    }
    AlertDialog(
        onDismissRequest = {},
        title = { Text("Interrupted Workout Found", fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    "${info.activityMode.label} · ${info.activityName}",
                    color = Color.White,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    "${formatTime(info.timerS)} · $distStr · ${info.caloriesKcal} kcal",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                )
                Text(
                    if (info.canResume) {
                        "Your previous session was auto-saved before exit. Resume seamlessly into one single .fit file, save it to History, or discard it."
                    } else {
                        "An auto-saved .fit backup was found. Save it to History to upload to Garmin Connect, or discard it."
                    },
                    fontSize = 13.sp,
                )
                Spacer(Modifier.height(2.dp))
                if (info.canResume) {
                    Button(
                        onClick = onResume,
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF0284C7)),
                    ) {
                        Text("▶ Resume Workout (Single .FIT)")
                    }
                }
                Button(
                    onClick = onSaveToHistory,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF334155)),
                ) {
                    Text("💾 Save to History (Upload Later)")
                }
                Button(
                    onClick = onDiscard,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
                ) {
                    Text("🗑 Discard")
                }
            }
        },
        confirmButton = {},
    )
}

@Composable
private fun FinishWorkoutDialog(
    state: WorkoutUiSnapshot,
    onSaveAndUpload: () -> Unit,
    onSaveLocally: () -> Unit,
    onDiscard: () -> Unit,
    onDismiss: () -> Unit,
) {
    val distStr = if (state.activityMode == ActivityMode.ROW) {
        "${state.distanceM.roundToInt()} m"
    } else {
        "${"%.2f".format(state.distanceM / 1000.0)} km"
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Finish Workout", fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    "${formatTime(state.timerS)} · $distStr",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                )
                Text(
                    "Save and upload to Garmin Connect, keep only a local .fit file, or discard without saving.",
                    fontSize = 13.sp,
                )
                Spacer(Modifier.height(2.dp))
                Button(
                    onClick = onSaveAndUpload,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF0284C7)),
                ) {
                    Text("⬆ Save & Upload to Garmin")
                }
                Button(
                    onClick = onSaveLocally,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF334155)),
                ) {
                    Text("💾 Save Locally Only (No Upload)")
                }
                Button(
                    onClick = onDiscard,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
                ) {
                    Text("🗑 Discard Workout (Don't Save)")
                }
            }
        },
        confirmButton = {},
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel (Keep Going)") }
        },
    )
}

@Composable
private fun PostRideSummaryDialog(
    summary: PostRideSummary,
    onRetryUpload: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(summary.activityName, fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(summary.fitFilename, color = Color(0xFF94A3B8), fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                val distStr = if (summary.activityMode == ActivityMode.ROW) "${(summary.distanceKm * 1000).roundToInt()} m" else "${"%.2f".format(summary.distanceKm)} km"
                Text("Distance: $distStr · Time: ${formatTime(summary.timerS)} · Avg: ${"%.1f".format(summary.avgSpeedKmh)} km/h", fontSize = 13.sp)
                Text("Power: ${summary.avgPowerW} W (NP ${summary.npWatts} W) · Work: ${"%.1f".format(summary.workKj)} kJ", fontSize = 13.sp)
                Text("HR: ${summary.avgHrBpm ?: "--"} / ${summary.maxHrBpm ?: "--"} bpm · Calories: ${summary.caloriesKcal} kcal", fontSize = 13.sp)
                Text("Elevation: ↑${summary.ascentM}m · ↓${summary.descentM}m", fontSize = 13.sp)
                Spacer(Modifier.height(4.dp))
                Text(
                    summary.message,
                    color = if (summary.uploaded) Color(0xFF86EFAC) else Color(0xFFFDE68A),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        },
        confirmButton = { Button(onClick = onDismiss) { Text("Done") } },
        dismissButton = {
            if (!summary.uploaded) {
                val lbl = if (summary.message == "Saved locally") "Upload to Garmin" else "Retry Garmin Upload"
                TextButton(onClick = onRetryUpload) { Text(lbl) }
            }
        },
    )
}

@Composable
private fun HudMetric(
    label: String,
    value: String,
    unit: String = "",
    valueColor: Color = Color.White,
    badge: String? = null,
    badgeColor: Color? = null,
    sub: String? = null,
    onClick: (() -> Unit)? = null,
) {
    Column(
        modifier = if (onClick != null) Modifier.clip(RoundedCornerShape(6.dp)).clickable { onClick() }.padding(horizontal = 3.dp) else Modifier,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(label, color = Color(0xFF94A3B8), fontSize = 9.sp, fontWeight = FontWeight.Bold)
            if (badge != null && badgeColor != null) {
                Text(
                    badge,
                    color = badgeColor,
                    fontSize = 8.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.clip(RoundedCornerShape(99.dp)).background(badgeColor.copy(alpha = 0.18f)).padding(horizontal = 4.dp),
                )
            }
        }
        Row(verticalAlignment = Alignment.Bottom) {
            Text(value, color = valueColor, fontSize = 16.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
            if (unit.isNotEmpty()) {
                Text(" $unit", color = Color(0xFF94A3B8), fontSize = 10.sp)
            }
        }
        if (sub != null) {
            Text(sub, color = Color(0xFF94A3B8), fontSize = 8.sp, fontFamily = FontFamily.Monospace)
        }
    }
}

@Composable
private fun DashCard(label: String, big: String, sub: String, modifier: Modifier = Modifier, valueColor: Color = Color.White) {
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(Color(0xC8111827))
            .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(12.dp))
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(label, color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.7.sp)
        Text(big, color = valueColor, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, fontFamily = FontFamily.Monospace, maxLines = 1)
        Text(sub, color = Color(0xFF94A3B8), fontSize = 10.sp, fontFamily = FontFamily.Monospace, maxLines = 1)
    }
}

@Composable
private fun StatusPill(label: String, dotColor: Color?, onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(99.dp))
            .background(Color(0xCC0D121C))
            .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(99.dp))
            .clickable { onClick() }
            .padding(horizontal = 9.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (dotColor != null) Box(modifier = Modifier.size(7.dp).clip(CircleShape).background(dotColor))
        Text(label, color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.Medium)
    }
}

@Composable
private fun ResStepBtn(symbol: String, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .size(22.dp)
            .clip(RoundedCornerShape(5.dp))
            .background(Color.White.copy(alpha = 0.10f))
            .border(1.dp, Color.White.copy(alpha = 0.15f), RoundedCornerShape(5.dp))
            .clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        Text(symbol, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun ActionBtn(label: String, primary: Boolean = false, danger: Boolean = false, onClick: () -> Unit) {
    val bg = when {
        primary -> Color(0xFF0284C7)
        danger -> Color(0x3CEF4444)
        else -> Color.White.copy(alpha = 0.10f)
    }
    val fg = if (danger) Color(0xFFFECACA) else Color.White
    Button(
        onClick = onClick,
        shape = RoundedCornerShape(8.dp),
        colors = ButtonDefaults.buttonColors(containerColor = bg, contentColor = fg),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp),
        modifier = Modifier.height(36.dp),
    ) {
        Text(label, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

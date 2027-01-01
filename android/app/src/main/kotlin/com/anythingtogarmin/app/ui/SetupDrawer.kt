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
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.anythingtogarmin.app.domain.ActivityMode
import com.anythingtogarmin.app.routing.GeocodeResult
import com.anythingtogarmin.app.service.LocalActivityItem
import com.anythingtogarmin.app.service.WorkoutController
import com.anythingtogarmin.app.service.WorkoutUiSnapshot
import kotlinx.coroutines.launch
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

enum class DrawerTab { ROUTE, DEVICES, HISTORY }

@Composable
fun SetupDrawer(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    activeTab: DrawerTab,
    onSelectTab: (DrawerTab) -> Unit,
    buildMode: String,
    onBuildModeChange: (String) -> Unit,
    waypoints: List<Pair<Double, Double>>,
    onUndoWaypoint: () -> Unit,
    onClearWaypoints: () -> Unit,
    distStart: Pair<Double, Double>?,
    mapCenter: Pair<Double, Double>,
    onFlyTo: (Double, Double) -> Unit,
    onImportGpxClick: () -> Unit,
    onShareFitFile: (File) -> Unit,
    onToast: (String) -> Unit,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val scope = rememberCoroutineScope()
    var showGarminLogin by remember { mutableStateOf(false) }

    Column(
        modifier = modifier
            .width(355.dp)
            .fillMaxHeight()
            .clip(RoundedCornerShape(14.dp))
            .background(Color(0xEB0D121C))
            .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(14.dp)),
    ) {
        // Tabs header
        Row(
            modifier = Modifier.fillMaxWidth().border(0.5.dp, Color.White.copy(alpha = 0.1f)),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (state.activityMode == ActivityMode.BIKE || state.activityMode == ActivityMode.ROW) {
                val tabLbl = if (state.activityMode == ActivityMode.ROW) "Row Workout" else if (state.bikeSubmode == "workout") "Workout" else "Route"
                DrawerTabBtn(tabLbl, activeTab == DrawerTab.ROUTE, Modifier.weight(1f)) { onSelectTab(DrawerTab.ROUTE) }
            }
            DrawerTabBtn("Devices & Fit", activeTab == DrawerTab.DEVICES, Modifier.weight(1f)) { onSelectTab(DrawerTab.DEVICES) }
            val histLbl = if (state.unsyncedCount > 0) "History (${state.unsyncedCount})" else "History"
            DrawerTabBtn(histLbl, activeTab == DrawerTab.HISTORY, Modifier.weight(1f)) {
                onSelectTab(DrawerTab.HISTORY)
                controller.refreshHistory()
            }
            Box(
                modifier = Modifier.clickable { onClose() }.padding(horizontal = 10.dp, vertical = 10.dp),
            ) {
                Text("✕", color = Color(0xFF94A3B8), fontSize = 13.sp, fontWeight = FontWeight.Bold)
            }
        }

        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            when (activeTab) {
                DrawerTab.ROUTE -> if (state.activityMode == ActivityMode.ROW) {
                    RowWorkoutBuilderPanel(state = state, controller = controller, onToast = onToast)
                } else RouteBuilderPanel(
                    state = state,
                    controller = controller,
                    buildMode = buildMode,
                    onBuildModeChange = onBuildModeChange,
                    waypoints = waypoints,
                    onUndoWaypoint = onUndoWaypoint,
                    onClearWaypoints = onClearWaypoints,
                    distStart = distStart,
                    mapCenter = mapCenter,
                    onFlyTo = onFlyTo,
                    onImportGpxClick = onImportGpxClick,
                    onToast = onToast,
                )
                DrawerTab.DEVICES -> DevicesAndSettingsPanel(
                    state = state,
                    controller = controller,
                    onOpenGarminLogin = { showGarminLogin = true },
                    onToast = onToast,
                )
                DrawerTab.HISTORY -> HistoryPanel(
                    state = state,
                    controller = controller,
                    onShareFitFile = onShareFitFile,
                    onToast = onToast,
                )
            }
        }
    }

    if (showGarminLogin) {
        GarminLoginDialog(
            controller = controller,
            onDismiss = { showGarminLogin = false },
            onToast = onToast,
        )
    }
}

@Composable
private fun RowWorkoutBuilderPanel(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    onToast: (String) -> Unit,
) {
    var durText by remember { mutableStateOf("25") }
    var kcalText by remember { mutableStateOf("") }
    var intensity by remember { mutableStateOf("moderate") }
    var style by remember { mutableStateOf("mixed") }

    SectionTitle("Row Mode")
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        SmallBtn("Free Row", primary = state.rowSubmode == "free", modifier = Modifier.weight(1f)) {
            controller.setRowSubmode("free")?.let(onToast)
        }
        SmallBtn("Workout", primary = state.rowSubmode == "workout", modifier = Modifier.weight(1f)) {
            controller.setRowSubmode("workout")?.let(onToast)
        }
    }

    if (state.rowSubmode == "workout") {
        Text(
            "Set time, intensity, and optional target calories for a structured rowing routine (target /500m split, SPM, watts, level 1–15).",
            color = Color(0xFF94A3B8), fontSize = 11.sp, lineHeight = 14.sp,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            NumericField("Time (min)", durText, Modifier.weight(1f)) { durText = it }
            NumericField("Target kcal", kcalText, Modifier.weight(1f)) { kcalText = it }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            listOf(15, 20, 30, 45).forEach { m ->
                SmallBtn("${m}m", modifier = Modifier.weight(1f)) { durText = m.toString() }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            listOf("easy" to "Easy", "moderate" to "Tempo", "hard" to "Hard", "intervals" to "HIIT").forEach { (k, lbl) ->
                SmallBtn(lbl, primary = intensity == k, modifier = Modifier.weight(1f)) { intensity = k }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            listOf("mixed" to "Mix", "pyramid" to "Pyramid", "ramps" to "Ladder", "surges" to "Surges", "classic" to "Classic").forEach { (k, lbl) ->
                SmallBtn(lbl, primary = style == k, modifier = Modifier.weight(1f)) { style = k }
            }
        }
        SmallBtn("Generate Rowing Routine", primary = true, modifier = Modifier.fillMaxWidth()) {
            val dur = durText.toIntOrNull() ?: 25
            val tgt = kcalText.toIntOrNull()?.takeIf { it > 0 }
            controller.generateRowWorkout(dur, intensity, tgt, style)
                .onSuccess { onToast("Row routine ready: ${it.name} (~${it.estKcal} kcal)") }
                .onFailure { onToast(it.message ?: "Failed to generate routine") }
        }

        state.rowStructuredWorkout?.let { wo ->
            Text(
                "${wo.name} · ${wo.steps.size} blocks · Avg ${wo.avgTargetWatts}W · ~${wo.estKcal} kcal",
                color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.SemiBold,
            )
            if (wo.note.isNotBlank()) {
                Text(wo.note, color = Color(0xFFFDE68A), fontSize = 10.sp, lineHeight = 13.sp)
            }
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                wo.steps.forEach { st ->
                    val col = when (st.kind) {
                        "work" -> Color(0xFFF59E0B)
                        "steady" -> Color(0xFF22C55E)
                        "warmup" -> Color(0xFF38BDF8)
                        else -> Color(0xFF94A3B8)
                    }
                    val spl = st.targetSplit500mS?.let { formatTime(it) } ?: "--:--"
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(6.dp))
                            .background(Color.White.copy(alpha = 0.05f))
                            .border(1.dp, col.copy(alpha = 0.5f), RoundedCornerShape(6.dp))
                            .padding(horizontal = 8.dp, vertical = 5.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(st.name, color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.Medium)
                        Text("${formatTime(st.durationS.toDouble())} · ${st.targetWatts}W · $spl · L${st.targetLevel}", color = Color(0xFFCBD5E1), fontSize = 10.sp, fontFamily = FontFamily.Monospace)
                    }
                }
            }
        }
    }
}

@Composable
private fun DrawerTabBtn(label: String, active: Boolean, modifier: Modifier, onClick: () -> Unit) {
    Column(
        modifier = modifier.clickable { onClick() }.padding(vertical = 10.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = label,
            color = if (active) Color.White else Color(0xFF94A3B8),
            fontSize = 12.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
        )
        Spacer(Modifier.height(4.dp))
        Box(
            modifier = Modifier
                .fillMaxWidth(0.75f)
                .height(2.dp)
                .background(if (active) Color(0xFF38BDF8) else Color.Transparent)
        )
    }
}

@Composable
private fun RouteBuilderPanel(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    buildMode: String,
    onBuildModeChange: (String) -> Unit,
    waypoints: List<Pair<Double, Double>>,
    onUndoWaypoint: () -> Unit,
    onClearWaypoints: () -> Unit,
    distStart: Pair<Double, Double>?,
    mapCenter: Pair<Double, Double>,
    onFlyTo: (Double, Double) -> Unit,
    onImportGpxClick: () -> Unit,
    onToast: (String) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var searchQuery by remember { mutableStateOf("") }
    var searchResults by remember { mutableStateOf<List<GeocodeResult>>(emptyList()) }
    var roundTrip by remember { mutableStateOf(false) }
    var distKmTxt by remember { mutableStateOf("20") }
    var distStyle by remember { mutableStateOf("loop") }
    var woMinTxt by remember { mutableStateOf("40") }
    var woKcalTxt by remember { mutableStateOf("") }
    var woIntensity by remember { mutableStateOf("moderate") }
    var woStyle by remember { mutableStateOf("mixed") }
    var busy by remember { mutableStateOf(false) }

    SectionTitle("Bike Mode")
    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        SmallBtn("A → B", primary = buildMode == "p2p", modifier = Modifier.weight(1f)) {
            onBuildModeChange("p2p")
            controller.setBikeSubmode("route")?.let(onToast)
        }
        SmallBtn("Distance", primary = buildMode == "distance", modifier = Modifier.weight(1f)) {
            onBuildModeChange("distance")
            controller.setBikeSubmode("route")?.let(onToast)
        }
        SmallBtn("Workout", primary = buildMode == "workout", modifier = Modifier.weight(1f)) {
            onBuildModeChange("workout")
            controller.setBikeSubmode("workout")?.let(onToast)
        }
    }

    if (buildMode != "workout") {
        SectionTitle("Search Location")
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = searchQuery,
                onValueChange = { searchQuery = it },
                placeholder = { Text("City, climb...", fontSize = 12.sp) },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
            SmallBtn("Go") {
                if (searchQuery.isNotBlank()) {
                    scope.launch { searchResults = controller.geocode(searchQuery) }
                }
            }
        }
        for (item in searchResults) {
            ListCard(item.name.take(48), "Go") {
                onFlyTo(item.lat, item.lon)
                searchResults = emptyList()
            }
        }
    }

    if (buildMode == "workout") {
        Text("Set time, intensity & optional target kcal for an auto-resistance routine.", color = Color(0xFF94A3B8), fontSize = 11.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedTextField(
                value = woMinTxt,
                onValueChange = { woMinTxt = it },
                label = { Text("Time (min)", fontSize = 10.sp) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                modifier = Modifier.weight(1f),
            )
            OutlinedTextField(
                value = woKcalTxt,
                onValueChange = { woKcalTxt = it },
                label = { Text("Target kcal", fontSize = 10.sp) },
                placeholder = { Text("Auto", fontSize = 11.sp) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                modifier = Modifier.weight(1f),
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            for (m in listOf(20, 30, 45, 60)) {
                SmallBtn("${m}m", modifier = Modifier.weight(1f)) { woMinTxt = m.toString() }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            for ((k, lbl) in listOf("easy" to "Easy", "moderate" to "Mod", "hard" to "Hard", "intervals" to "HIIT")) {
                SmallBtn(lbl, primary = woIntensity == k, modifier = Modifier.weight(1f)) { woIntensity = k }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            for ((k, lbl) in listOf("mixed" to "Mix", "pyramid" to "Pyramid", "ramps" to "Ramps", "surges" to "Surges", "classic" to "Classic")) {
                SmallBtn(lbl, primary = woStyle == k, modifier = Modifier.weight(1f)) { woStyle = k }
            }
        }
        SmallBtn("Generate Routine", primary = true, modifier = Modifier.fillMaxWidth()) {
            val mins = woMinTxt.toIntOrNull() ?: 40
            val kcal = woKcalTxt.trim().toIntOrNull()?.takeIf { it > 0 }
            val res = controller.generateWorkout(mins, woIntensity, kcal, woStyle)
            res.onSuccess { onToast("Routine ready: ${it.name} (~${it.estKcal} kcal)") }
                .onFailure { onToast(it.message ?: "Failed") }
        }
        state.structuredWorkout?.let { wo ->
            Text(
                "${wo.name} · ${wo.steps.size} blocks · Avg ${wo.avgTargetWatts}W · ~${wo.estKcal} kcal · TSS ${wo.estTss.roundToInt()}",
                color = Color(0xFFCBD5E1),
                fontSize = 11.sp,
            )
            if (wo.note.isNotBlank()) {
                Text(wo.note, color = Color(0xFFFDE68A), fontSize = 11.sp)
            }
            for (st in wo.steps) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(6.dp))
                        .background(Color.White.copy(alpha = 0.05f))
                        .padding(horizontal = 8.dp, vertical = 5.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(st.name, color = Color.White, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    Text("${formatTime(st.durationS.toDouble())} · ${st.targetWatts}W · L${st.targetLevel}", color = Color(0xFF94A3B8), fontSize = 10.sp, fontFamily = FontFamily.Monospace)
                }
            }
        }
    } else if (buildMode == "p2p") {
        Text("Tap map to add points (Start, via, End).", color = Color(0xFF94A3B8), fontSize = 11.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("${waypoints.size} point(s)", color = Color(0xFFCBD5E1), fontSize = 12.sp, modifier = Modifier.weight(1f))
            SmallBtn("Undo") { onUndoWaypoint() }
            SmallBtn("Clear") { onClearWaypoints() }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = roundTrip, onCheckedChange = { roundTrip = it })
            Text("Round trip (A → B → A)", color = Color.White, fontSize = 12.sp)
        }
        SmallBtn(if (busy) "Routing..." else "Create Route (A → B)", primary = true, modifier = Modifier.fillMaxWidth()) {
            if (!busy) {
                busy = true
                scope.launch {
                    val res = controller.buildP2PRoute(waypoints, roundTrip)
                    busy = false
                    res.onSuccess {
                        onClearWaypoints()
                        onToast("Route ready: ${"%.1f".format(it.totalDistanceM / 1000.0)} km (+${it.totalAscentM.roundToInt()}m)")
                    }.onFailure { onToast(it.message ?: "Routing failed") }
                }
            }
        }
    } else {
        Text("Tap map for Start (or uses map center).", color = Color(0xFF94A3B8), fontSize = 11.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = distKmTxt,
                onValueChange = { distKmTxt = it },
                label = { Text("km", fontSize = 10.sp) },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                modifier = Modifier.weight(1f),
            )
            SmallBtn("Loop", primary = distStyle == "loop") { distStyle = "loop" }
            SmallBtn("Out/Back", primary = distStyle == "out_and_back") { distStyle = "out_and_back" }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            SmallBtn(if (busy) "Generating..." else "Generate", primary = true, modifier = Modifier.weight(1f)) {
                if (!busy) {
                    busy = true
                    val (la, lo) = distStart ?: mapCenter
                    scope.launch {
                        val res = controller.buildDistanceRoute(la, lo, distKmTxt.toDoubleOrNull() ?: 20.0, distStyle)
                        busy = false
                        res.onSuccess { onToast("Generated ${it.name} (+${it.totalAscentM.roundToInt()}m)") }
                            .onFailure { onToast(it.message ?: "Failed") }
                    }
                }
            }
            SmallBtn("Variant") {
                if (!busy) {
                    busy = true
                    val (la, lo) = distStart ?: mapCenter
                    scope.launch {
                        val res = controller.buildDistanceRoute(la, lo, distKmTxt.toDoubleOrNull() ?: 20.0, distStyle, System.nanoTime())
                        busy = false
                        res.onSuccess { onToast("Generated ${it.name}") }
                            .onFailure { onToast(it.message ?: "Failed") }
                    }
                }
            }
        }
    }

    if (buildMode != "workout") {
    HorizontalDivider(color = Color.White.copy(alpha = 0.08f))
    SectionTitle("Current & Saved Routes")
    val curR = state.route
    if (curR != null) {
        val baseW = if (state.riderProfile.flatPowerW >= 50) state.riderProfile.flatPowerW.toDouble() else state.settings.ftpWatts * 0.85
        val etaS = curR.estimateTimeSec(0.0, baseW, state.settings.weightKg + state.settings.bikeWeightKg, state.riderProfile.climbBoostPerPct, state.riderProfile.maxClimbBoost)
        Text(
            "${curR.name} • ${"%.1f".format(curR.totalDistanceM / 1000.0)} km • +${curR.totalAscentM.roundToInt()}m • ~${formatEstDuration(etaS)}",
            color = Color(0xFFCBD5E1),
            fontSize = 11.sp,
        )
    } else {
        Text("No route loaded", color = Color(0xFF94A3B8), fontSize = 11.sp)
    }
    Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
        SmallBtn("Import GPX", primary = true, modifier = Modifier.weight(1f)) { onImportGpxClick() }
        SmallBtn("Save") { controller.saveCurrentRoute()?.let(onToast) ?: onToast("Route saved") }
        SmallBtn("Clear", danger = true) { controller.clearRoute()?.let(onToast) }
        SmallBtn("Demo") { controller.loadDemoRoute(); onToast("Loaded demo alpine loop") }
    }
    for (r in state.savedRoutes) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(7.dp))
                .background(Color.White.copy(alpha = 0.05f))
                .clickable { controller.loadSavedRoute(r.filename)?.let(onToast) ?: onToast("Loaded ${r.name}") }
                .padding(horizontal = 8.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(r.name, color = Color.White, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text("${"%.1f".format(r.distanceKm)}km +${r.ascentM}m", color = Color(0xFF94A3B8), fontSize = 10.sp, modifier = Modifier.padding(horizontal = 6.dp))
            Text("✕", color = Color(0xFFFCA5A5), fontSize = 11.sp, modifier = Modifier.clickable { controller.deleteSavedRoute(r.filename) }.padding(4.dp))
        }
    }
    }
}

@Composable
private fun DevicesAndSettingsPanel(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    onOpenGarminLogin: () -> Unit,
    onToast: (String) -> Unit,
) {
    val s = state.settings
    val modeLbl = when (state.activityMode) {
        ActivityMode.BIKE -> "Bike"
        ActivityMode.WALK -> "Treadmill"
        ActivityMode.ROW -> "Rower"
    }

    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
        SectionTitle("Bluetooth Devices")
        SmallBtn("Scan") { controller.ble.triggerScan(); onToast("Scanning BLE...") }
    }

    Text("$modeLbl: ${state.equipmentStatus}", color = Color(0xFF94A3B8), fontSize = 11.sp)
    val savedEq = s.preferredEquipmentFor(state.activityMode)
    if (savedEq.isNotBlank()) {
        PrefRow("★ Saved $modeLbl: $savedEq") { controller.clearPreferredBle(false) }
    }
    for (d in state.discoveredEquipment) {
        ListCard(
            title = (if (d.preferred) "★ " else "") + d.name,
            right = "${d.rssi ?: ""} ${if (d.connected) "✓" else "Connect"}".trim(),
            connected = d.connected,
        ) {
            controller.connectBleDevice(false, d.address)
            onToast("Connecting & saving ${d.name}...")
        }
    }

    Text("Garmin Watch HR: ${state.hrStatus}", color = Color(0xFF94A3B8), fontSize = 11.sp)
    if (s.preferredHr.isNotBlank()) {
        PrefRow("★ Saved HR: ${s.preferredHr}") { controller.clearPreferredBle(true) }
    }
    for (d in state.discoveredHrs) {
        ListCard(
            title = (if (d.preferred) "★ " else "") + d.name,
            right = "${d.rssi ?: ""} ${if (d.connected) "✓" else "Connect"}".trim(),
            connected = d.connected,
        ) {
            controller.connectBleDevice(true, d.address)
            onToast("Connecting & saving ${d.name}...")
        }
    }

    HorizontalDivider(color = Color.White.copy(alpha = 0.08f))
    SectionTitle("Hands-Free Automation")
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Checkbox(checked = s.autoStart, onCheckedChange = { v -> controller.updateSettings { it.copy(autoStart = v) } })
        Text("Auto-Start", color = Color.White, fontSize = 12.sp)
        Checkbox(checked = s.autoPause, onCheckedChange = { v -> controller.updateSettings { it.copy(autoPause = v) } })
        Text("Auto-Pause (${s.autoPauseDelayS}s)", color = Color.White, fontSize = 12.sp)
    }
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        SmallBtn("Delay -1s") { controller.updateSettings { it.copy(autoPauseDelayS = it.autoPauseDelayS - 1) } }
        SmallBtn("Delay +1s") { controller.updateSettings { it.copy(autoPauseDelayS = it.autoPauseDelayS + 1) } }
    }

    HorizontalDivider(color = Color.White.copy(alpha = 0.08f))
    SectionTitle("Auto-Resistance (Bike)")
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        SmallBtn("Lvl 1-32", primary = s.resistanceMode == "level", modifier = Modifier.weight(1f)) { controller.updateSettings { it.copy(resistanceMode = "level") } }
        SmallBtn("Auto", primary = s.resistanceMode == "auto", modifier = Modifier.weight(1f)) { controller.updateSettings { it.copy(resistanceMode = "auto") } }
        SmallBtn("Sim 0x11", primary = s.resistanceMode == "sim", modifier = Modifier.weight(1f)) { controller.updateSettings { it.copy(resistanceMode = "sim") } }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        NumericField("Diff %", s.difficultyPct.roundToInt().toString(), Modifier.weight(1f)) { v ->
            v.toDoubleOrNull()?.let { d -> controller.updateSettings { it.copy(difficultyPct = d) } }
        }
        NumericField("Flat Lvl", s.baseLevel.toString(), Modifier.weight(1f)) { v ->
            v.toIntOrNull()?.let { d -> controller.updateSettings { it.copy(baseLevel = d) } }
        }
        NumericField("Max Lvl", s.maxLevel.toString(), Modifier.weight(1f)) { v ->
            v.toIntOrNull()?.let { d -> controller.updateSettings { it.copy(maxLevel = d) } }
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        SmallBtn(
            if (s.rowAutoResistance) "Rower Auto-Res (exp.): ON" else "Rower Auto-Res (exp.): OFF",
            primary = s.rowAutoResistance,
            modifier = Modifier.weight(1.4f),
        ) {
            controller.updateSettings { it.copy(rowAutoResistance = !it.rowAutoResistance) }
        }
        NumericField("Row Base Lvl", s.rowBaseLevel.toString(), Modifier.weight(1f)) { v ->
            v.toIntOrNull()?.let { d -> controller.updateSettings { it.copy(rowBaseLevel = d) } }
        }
    }

    HorizontalDivider(color = Color.White.copy(alpha = 0.08f))
    SectionTitle("Rider Profile & Garmin Connect")
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        NumericField("Weight kg", "%.1f".format(s.weightKg), Modifier.weight(1f)) { v ->
            v.toDoubleOrNull()?.let { d -> controller.updateSettings { it.copy(weightKg = d) } }
        }
        NumericField("Height cm", s.heightCm.roundToInt().toString(), Modifier.weight(1f)) { v ->
            v.toDoubleOrNull()?.let { d -> controller.updateSettings { it.copy(heightCm = d) } }
        }
        NumericField("Age", s.age.toString(), Modifier.weight(1f)) { v ->
            v.toIntOrNull()?.let { d -> controller.updateSettings { it.copy(age = d) } }
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        SmallBtn("Male", primary = s.sex == "male", modifier = Modifier.weight(1f)) { controller.updateSettings { it.copy(sex = "male") } }
        SmallBtn("Female", primary = s.sex == "female", modifier = Modifier.weight(1f)) { controller.updateSettings { it.copy(sex = "female") } }
        NumericField("FTP W", s.ftpWatts.toString(), Modifier.weight(1f)) { v ->
            v.toIntOrNull()?.let { d -> controller.updateSettings { it.copy(ftpWatts = d) } }
        }
        NumericField("Max HR", s.maxHrBpm.toString(), Modifier.weight(1f)) { v ->
            v.toIntOrNull()?.let { d -> controller.updateSettings { it.copy(maxHrBpm = d) } }
        }
    }

    Box(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(if (state.garminAuthenticated) Color(0x1F22C55E) else Color.White.copy(alpha = 0.05f))
            .border(1.dp, if (state.garminAuthenticated) Color(0xFF22C55E) else Color.White.copy(alpha = 0.12f), RoundedCornerShape(8.dp))
            .padding(10.dp),
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(
                if (state.garminAuthenticated) "Garmin: ${state.garminEmail.ifBlank { "Signed in" }}" else "Garmin Connect: Not signed in",
                color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold,
            )
            if (state.garminAuthenticated) {
                Text("${state.garminDeviceName} • ID #${state.garminProductId} • FW ${state.garminSwVersion}", color = Color(0xFF94A3B8), fontSize = 10.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    SmallBtn("Switch Account") { onOpenGarminLogin() }
                    SmallBtn("Sign Out", danger = true) { controller.garminLogout(); onToast("Signed out of Garmin") }
                }
            } else {
                SmallBtn("Sign In to Garmin Connect", primary = true) { onOpenGarminLogin() }
            }
        }
    }
}

@Composable
private fun HistoryPanel(
    state: WorkoutUiSnapshot,
    controller: WorkoutController,
    onShareFitFile: (File) -> Unit,
    onToast: (String) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var filter by remember { mutableStateOf("all") }
    var syncing by remember { mutableStateOf(false) }

    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
        SectionTitle("${state.activities.size} .FIT file(s)")
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            SmallBtn("↻") { controller.refreshHistory() }
            SmallBtn(
                label = if (syncing) "Syncing..." else if (state.unsyncedCount > 0) "Sync ${state.unsyncedCount}" else "Synced ✓",
                primary = state.unsyncedCount > 0,
            ) {
                if (!syncing && state.unsyncedCount > 0) {
                    syncing = true
                    scope.launch {
                        val msg = controller.syncAllUnsynced()
                        syncing = false
                        onToast(msg)
                    }
                }
            }
        }
    }

    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        for ((k, lbl) in listOf("all" to "All", "unsynced" to "Unsynced", "bike" to "Bike", "walk" to "Walk", "row" to "Row")) {
            SmallBtn(lbl, primary = filter == k) { filter = k }
        }
    }

    val filtered = state.activities.filter { item ->
        when (filter) {
            "all" -> true
            "unsynced" -> !item.synced
            else -> item.mode == filter
        }
    }
    if (filtered.isEmpty()) {
        Text("No matching local .FIT files", color = Color(0xFF94A3B8), fontSize = 12.sp)
    } else {
        val dtFmt = remember { SimpleDateFormat("MMM dd, HH:mm", Locale.getDefault()) }
        for (item in filtered) {
            ActivityHistoryCard(
                item = item,
                dateStr = dtFmt.format(Date((item.startUnixTs * 1000.0).toLong())),
                onUpload = {
                    scope.launch {
                        onToast("Uploading ${item.filename}...")
                        val (_, msg) = controller.uploadActivityFile(item.filename)
                        onToast(msg)
                    }
                },
                onShare = { onShareFitFile(item.file) },
            )
        }
    }
}

@Composable
private fun ActivityHistoryCard(
    item: LocalActivityItem,
    dateStr: String,
    onUpload: () -> Unit,
    onShare: () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(Color.White.copy(alpha = 0.05f))
            .border(1.dp, Color.White.copy(alpha = 0.1f), RoundedCornerShape(8.dp))
            .padding(8.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                item.sportLabel,
                color = Color(0xFF7DD3FC),
                fontSize = 10.sp,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.clip(RoundedCornerShape(99.dp)).background(Color(0x2838BDF8)).padding(horizontal = 6.dp, vertical = 1.dp),
            )
            Text(item.activityName, color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text(dateStr, color = Color(0xFF94A3B8), fontSize = 10.sp)
        }
        val distStr = if (item.mode == "row") "${item.distanceM.roundToInt()} m" else "${"%.2f".format(item.distanceM / 1000.0)} km"
        val meta = buildList {
            add(distStr)
            add(formatTime(item.timerS))
            item.avgPower?.let { add("${it}W") }
            item.avgHr?.let { add("$it bpm") }
            if (item.caloriesKcal > 0) add("${item.caloriesKcal} kcal")
        }.joinToString(" · ")
        Text(meta, color = Color(0xFF94A3B8), fontSize = 11.sp, fontFamily = FontFamily.Monospace)
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            val (badgeTxt, badgeColor) = when (item.syncState) {
                "synced" -> "Synced ✓" to Color(0xFF86EFAC)
                "unsynced" -> "Unsynced" to Color(0xFFFDE68A)
                else -> "Local FIT" to Color(0xFF94A3B8)
            }
            Text(badgeTxt, color = badgeColor, fontSize = 10.sp, fontWeight = FontWeight.Bold)
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (!item.synced) SmallBtn("↑ Garmin") { onUpload() }
                SmallBtn("Share") { onShare() }
            }
        }
    }
}

@Composable
private fun GarminLoginDialog(
    controller: WorkoutController,
    onDismiss: () -> Unit,
    onToast: (String) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var mfaCode by remember { mutableStateOf("") }
    var needsMfa by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }

    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text("Garmin Connect Sign In") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (!needsMfa) {
                    OutlinedTextField(value = email, onValueChange = { email = it }, label = { Text("Email") }, singleLine = true)
                    OutlinedTextField(
                        value = password,
                        onValueChange = { password = it },
                        label = { Text("Password") },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                    )
                } else {
                    OutlinedTextField(
                        value = mfaCode,
                        onValueChange = { mfaCode = it },
                        label = { Text("2FA / MFA Code") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    )
                }
                if (status.isNotBlank()) Text(status, color = Color(0xFFFDE68A), fontSize = 12.sp)
            }
        },
        confirmButton = {
            Button(
                enabled = !busy,
                onClick = {
                    busy = true
                    status = if (needsMfa) "Verifying 2FA..." else "Authenticating..."
                    scope.launch {
                        val res = if (needsMfa) controller.garminSubmitMfa(mfaCode) else controller.garminStartLogin(email.trim(), password)
                        busy = false
                        if (res.ok) {
                            onToast(res.message)
                            onDismiss()
                        } else if (res.needsMfa) {
                            needsMfa = true
                            status = res.message
                        } else {
                            status = res.message
                        }
                    }
                },
            ) { Text(if (needsMfa) "Verify" else "Sign In") }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
private fun SectionTitle(text: String) {
    Text(text.uppercase(), color = Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.8.sp)
}

@Composable
private fun PrefRow(text: String, onClear: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).background(Color.White.copy(alpha = 0.04f)).padding(horizontal = 8.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text, color = Color(0xFFCBD5E1), fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        Text("✕", color = Color(0xFF94A3B8), fontSize = 11.sp, modifier = Modifier.clickable { onClear() }.padding(4.dp))
    }
}

@Composable
private fun ListCard(title: String, right: String, connected: Boolean = false, onClick: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(7.dp))
            .background(if (connected) Color(0x1F22C55E) else Color.White.copy(alpha = 0.05f))
            .border(1.dp, if (connected) Color(0xFF22C55E) else Color.Transparent, RoundedCornerShape(7.dp))
            .clickable { onClick() }
            .padding(horizontal = 8.dp, vertical = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(title, color = Color.White, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        Text(right, color = Color(0xFF94A3B8), fontSize = 11.sp)
    }
}

@Composable
private fun NumericField(label: String, value: String, modifier: Modifier = Modifier, onCommit: (String) -> Unit) {
    var txt by remember(value) { mutableStateOf(value) }
    OutlinedTextField(
        value = txt,
        onValueChange = {
            txt = it
            onCommit(it)
        },
        label = { Text(label, fontSize = 9.sp, maxLines = 1) },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
        modifier = modifier,
    )
}

@Composable
fun SmallBtn(
    label: String,
    primary: Boolean = false,
    danger: Boolean = false,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    val bg = when {
        primary -> Color(0xFF0284C7)
        danger -> Color(0x38EF4444)
        else -> Color.White.copy(alpha = 0.08f)
    }
    val fg = if (danger) Color(0xFFFECACA) else Color.White
    Button(
        onClick = onClick,
        modifier = modifier.height(34.dp),
        shape = RoundedCornerShape(8.dp),
        colors = ButtonDefaults.buttonColors(containerColor = bg, contentColor = fg),
        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 0.dp),
    ) {
        Text(label, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

package com.anythingtogarmin.app.service

import android.content.Context
import com.anythingtogarmin.app.ble.DiscoveredBleDevice
import com.anythingtogarmin.app.ble.DualBleManager
import com.anythingtogarmin.app.domain.ActiveWorkoutState
import com.anythingtogarmin.app.domain.ActivityMode
import com.anythingtogarmin.app.domain.CyclingPhysics
import com.anythingtogarmin.app.domain.NativeCounterTracker
import com.anythingtogarmin.app.domain.Physiology
import com.anythingtogarmin.app.domain.RideState
import com.anythingtogarmin.app.domain.RiderSettings
import com.anythingtogarmin.app.domain.StructuredWorkout
import com.anythingtogarmin.app.domain.StructuredWorkoutGenerator
import com.anythingtogarmin.app.fit.CyclingLapSummary
import com.anythingtogarmin.app.fit.CyclingRecordSample
import com.anythingtogarmin.app.fit.CyclingSessionSummary
import com.anythingtogarmin.app.fit.FitActivitySummary
import com.anythingtogarmin.app.fit.FitConstants
import com.anythingtogarmin.app.fit.FitEncoder
import com.anythingtogarmin.app.fit.WalkLapSummary
import com.anythingtogarmin.app.fit.WalkRecordSample
import com.anythingtogarmin.app.fit.WalkSessionSummary
import com.anythingtogarmin.app.routing.GeocodeResult
import com.anythingtogarmin.app.routing.RiderPowerProfile
import com.anythingtogarmin.app.routing.RouteGeometry
import com.anythingtogarmin.app.routing.RouteModel
import com.anythingtogarmin.app.routing.RouteRepository
import com.anythingtogarmin.app.routing.SavedRouteItem
import com.anythingtogarmin.app.sync.GarminLoginState
import com.anythingtogarmin.app.sync.GarminSyncClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.ArrayDeque
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

data class ChartPoint(
    val t: Double,
    val hr: Int?,
    val pwr: Int,
    val spd: Double,
    val inc: Double,
    val split: Double?,
    val spm: Int,
)

data class LocalActivityItem(
    val filename: String,
    val file: File,
    val sizeKb: Double,
    val startUnixTs: Double,
    val mode: String,
    val sportLabel: String,
    val activityName: String,
    val distanceM: Double,
    val timerS: Double,
    val caloriesKcal: Int,
    val avgHr: Int?,
    val avgPower: Int?,
    val ascentM: Double,
    val synced: Boolean,
    val syncState: String, // "synced" | "unsynced" | "untracked"
    val lastError: String = "",
)

data class PendingRecoveryInfo(
    val activityMode: ActivityMode,
    val activityName: String,
    val timerS: Double,
    val distanceM: Double,
    val caloriesKcal: Int,
    val savedTimestampMs: Long,
    val canResume: Boolean,
)

data class PostRideSummary(
    val activityMode: ActivityMode,
    val activityName: String,
    val fitFilename: String,
    val distanceKm: Double,
    val timerS: Double,
    val avgSpeedKmh: Double,
    val avgPowerW: Int,
    val npWatts: Int,
    val avgHrBpm: Int?,
    val maxHrBpm: Int?,
    val avgCadence: Int,
    val ascentM: Int,
    val descentM: Int,
    val caloriesKcal: Int,
    val workKj: Double,
    val totalSteps: Int,
    val uploaded: Boolean,
    val message: String,
)

data class WorkoutUiSnapshot(
    val activityMode: ActivityMode = ActivityMode.BIKE,
    val bikeSubmode: String = "route", // "route" | "workout"
    val structuredWorkout: StructuredWorkout? = null,
    val activeWorkoutState: ActiveWorkoutState? = null,
    val rowSubmode: String = "free", // "free" | "workout"
    val rowStructuredWorkout: StructuredWorkout? = null,
    val activeRowWorkoutState: ActiveWorkoutState? = null,
    val rowManualOffset: Int = 0,
    val rowTargetLevel: Int = 1,
    val rideState: RideState = RideState.IDLE,
    val autoPaused: Boolean = false,
    val settings: RiderSettings = RiderSettings(),
    val route: RouteModel? = null,
    val savedRoutes: List<SavedRouteItem> = emptyList(),
    val riderProfile: RiderPowerProfile = RiderPowerProfile(),
    val lat: Double = 46.2530,
    val lon: Double = 20.1414,
    val elevM: Double = 80.0,
    val bearingDeg: Double = 0.0,
    val gradePct: Double = 0.0,
    val effectiveGradePct: Double = 0.0,
    val routeDistM: Double = 0.0,
    val routeReversed: Boolean = false,
    val speedKmh: Double = 0.0,
    val powerWatts: Int = 0,
    val power3sW: Int = 0,
    val power10sW: Int = 0,
    val avgPowerW: Int = 0,
    val npWatts: Int? = null,
    val intensityFactor: Double? = null,
    val tss: Double? = null,
    val wPerKg: Double = 0.0,
    val cadenceRpm: Int = 0,
    val hrBpm: Int? = null,
    val hrBatteryPct: Int? = null,
    val targetLevel: Int = 18,
    val bikeLevel: Int = 18,
    val manualOffset: Int = 0,
    val timerS: Double = 0.0,
    val elapsedS: Double = 0.0,
    val distanceM: Double = 0.0,
    val ascentM: Double = 0.0,
    val descentM: Double = 0.0,
    val caloriesKcal: Int = 0,
    val workKj: Double = 0.0,
    val laps: Int = 0,
    // Walk
    val walkSport: String = "walking",
    val walkTargetSpeedKmh: Double = 5.0,
    val walkTargetInclinePct: Double = 0.0,
    val walkSteps: Int = 0,
    val walkCadenceSpm: Int = 0,
    val nativeWalkDistActive: Boolean = false,
    val nativeWalkStepsActive: Boolean = false,
    // Row
    val rowLevel: Int? = null,
    val rowMaxLevel: Int = 15,
    val rowSpm: Int = 0,
    val rowStrokes: Int = 0,
    val rowSplit500mS: Double? = null,
    val rowAvgSplit500mS: Double? = null,
    val rowBestSplit500mS: Double? = null,
    val rowDistPerStrokeM: Double = 0.0,
    val nativeRowDistActive: Boolean = false,
    val nativeRowStrokesActive: Boolean = false,
    // Devices & Garmin
    val equipmentConnected: Boolean = false,
    val equipmentName: String = "Not Connected",
    val equipmentStatus: String = "Scanning...",
    val hrConnected: Boolean = false,
    val hrName: String = "Not Connected",
    val hrStatus: String = "Scanning...",
    val discoveredEquipment: List<DiscoveredBleDevice> = emptyList(),
    val discoveredHrs: List<DiscoveredBleDevice> = emptyList(),
    val garminAuthenticated: Boolean = false,
    val garminEmail: String = "",
    val garminDeviceName: String = "Venu 4 - 45mm",
    val garminProductId: Int = FitConstants.GARMIN_PRODUCT_VENU_4,
    val garminSwVersion: String = "18.32",
    val activities: List<LocalActivityItem> = emptyList(),
    val unsyncedCount: Int = 0,
    val chartHistory: List<ChartPoint> = emptyList(),
    val lastEvent: String = "Build or load a route, or switch to Walk / Row.",
    val postRideSummary: PostRideSummary? = null,
    val pendingRecovery: PendingRecoveryInfo? = null,
)

class WorkoutController(context: Context) {
    private val appCtx = context.applicationContext
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val stateLock = Any()

    val activitiesDir = File(appCtx.filesDir, "activities").apply { mkdirs() }
    private val routesDir = File(appCtx.filesDir, "routes").apply { mkdirs() }
    private val tokensDir = File(appCtx.filesDir, "garmin_tokens").apply { mkdirs() }
    private val configFile = File(appCtx.filesDir, "settings.json")
    private val manifestFile = File(activitiesDir, ".sync_manifest.json")
    private val checkpointFile = File(activitiesDir, ".autosave_route_ride.fit")
    private val checkpointStateFile = File(activitiesDir, ".autosave_session_state.json")

    val routeRepo = RouteRepository(routesDir)
    val garmin = GarminSyncClient(tokensDir)

    @Volatile private var activityMode = ActivityMode.BIKE
    @Volatile private var bikeSubmode = "route" // "route" | "workout"
    private var structuredWorkout: StructuredWorkout? = null
    private var workoutStepIdx = 0
    private var workoutStepOffsetS = 0.0
    private var workoutCompleted = false
    @Volatile private var rideState = RideState.IDLE
    @Volatile private var settings = loadSettings()
    private var autoPaused = false
    private var inactiveSinceTs: Double? = null
    private var activeSinceTs: Double? = null

    private var route: RouteModel? = null
    private var routeDistM = 0.0
    private var routeReversed = false
    private var lat = 46.2530
    private var lon = 20.1414
    private var elevM = 80.0
    private var bearingDeg = 0.0
    private var gradePct = 0.0
    private var effectiveGradePct = 0.0
    private var lastElevM = 80.0

    private var speedKmh = 0.0
    private var powerWatts = 0
    private var cadenceRpm = 0
    private var lastNativePowerW = 0
    private var lastNativePowerTs = 0.0
    private var targetLevel = settings.baseLevel
    private var manualOffset = 0

    @Volatile private var hrBpm: Int? = null
    @Volatile private var hrRrMs: Int? = null
    @Volatile private var hrBatteryPct: Int? = null
    @Volatile private var hrLastTs = 0.0

    // Walk & Row state
    private var walkSport = "walking"
    private var walkTargetSpeedKmh = 5.0
    private var walkTargetInclinePct = 0.0
    private var walkStepsTotal = 0.0
    private var walkCadenceSpm = 0
    private var rowLevel = 1
    private val rowMaxLevel = 15
    @Volatile private var rowSubmode = "free" // "free" | "workout"
    private var rowStructuredWorkout: StructuredWorkout? = null
    private var rowWoStepIdx = 0
    private var rowWoStepOffsetS = 0.0
    private var rowWoCompleted = false
    private var rowManualOffset = 0
    private var rowTargetLevel = 1
    private val walkLaps = mutableListOf<WalkLapSummary>()
    private var walkLapStartIdx = 0
    private var walkLapStartTs = 0.0
    private var walkLapStartTimerS = 0.0
    private var walkLapStartDistM = 0.0
    private var walkLapStartKcal = 0.0
    private var walkLapStartStrokes = 0.0
    private var rowSpm = 0
    private var rowStrokesTotal = 0.0
    private var rowSplit500mS: Double? = null
    private var rowBestSplit500mS: Double? = null

    private val walkDistTracker = NativeCounterTracker(30.0, 5.0)
    private val walkStepsTracker = NativeCounterTracker(40.0, 6.0)
    private val rowDistTracker = NativeCounterTracker(40.0, 6.0)
    private val rowStrokesTracker = NativeCounterTracker(15.0, 8.0)

    // Session accumulators
    private var sessionStartTs = 0.0
    private var sessionElapsedS = 0.0
    private var sessionTimerS = 0.0
    private var sessionDistanceM = 0.0
    private var sessionCaloriesKcal = 0.0
    private var sessionAscentM = 0.0
    private var sessionDescentM = 0.0
    private var sessionWorkJ = 0.0
    private var lastRecordSec = -1
    private var lastCheckpointTs = 0.0

    private val cyclingSamples = mutableListOf<CyclingRecordSample>()
    private val walkSamples = mutableListOf<WalkRecordSample>()
    private val laps = mutableListOf<CyclingLapSummary>()
    private val pauseEvents = mutableListOf<Pair<Double, Int>>()
    private var lapStartIdx = 0
    private var lapStartTs = 0.0
    private var lapStartTimerS = 0.0
    private var lapStartDistM = 0.0
    private var lapStartKcal = 0.0
    private var lapStartAsc = 0.0
    private var lapStartDesc = 0.0
    private var lapStartWorkJ = 0.0
    private var nextAutoLapM = 1e12

    // Live rolling analytics
    private val powerTicks = ArrayDeque<Pair<Double, Int>>()
    private val npWin30 = ArrayDeque<Double>()
    private var npWin30Sum = 0.0
    private var npFourthSum = 0.0
    private var npFourthCount = 0
    private var pwr1HzSum = 0.0
    private var pwr1HzCount = 0
    private val chartHistory = ArrayDeque<ChartPoint>()

    // History & manifest
    private val syncManifest = HashMap<String, JSONObject>()
    private val fitSummaryCache = HashMap<String, Triple<Long, Long, FitActivitySummary>>()
    private var cachedActivities: List<LocalActivityItem> = emptyList()
    private var cachedSavedRoutes: List<SavedRouteItem> = emptyList()
    private var riderProfile: RiderPowerProfile = RiderPowerProfile()
    private var lastEvent = "Build or load a route, or switch to Walk / Row."
    private var postRideSummary: PostRideSummary? = null
    private var pendingRecovery: PendingRecoveryInfo? = null

    val ble = DualBleManager(
        context = appCtx,
        getMode = { activityMode },
        getSettings = { settings },
        onHrUpdate = { bpm, rr ->
            hrBpm = bpm; hrRrMs = rr; hrLastTs = System.currentTimeMillis() / 1000.0
        },
        onHrBattery = { pct -> hrBatteryPct = pct },
        onEquipmentReady = {
            if (activityMode == ActivityMode.BIKE) {
                synchronized(stateLock) { recomputeTargetResistance(forceBle = true) }
            }
        },
    )

    private val _uiState = MutableStateFlow(WorkoutUiSnapshot())
    val uiState: StateFlow<WorkoutUiSnapshot> = _uiState.asStateFlow()

    var onRideStateChanged: ((RideState) -> Unit)? = null

    private var tickJob: Job? = null

    init {
        loadSyncManifest()
        recoverPreviousCheckpoint()
        cachedSavedRoutes = routeRepo.listSavedRoutes()
        cachedActivities = computeLocalActivities()
        riderProfile = computeRiderPowerProfile()
        emitSnapshot()
    }

    fun startEngine() {
        ble.start()
        if (tickJob != null) return
        tickJob = scope.launch {
            var lastMono = System.nanoTime()
            while (isActive) {
                val t0 = System.nanoTime()
                val dt = ((t0 - lastMono) / 1_000_000_000.0).coerceIn(0.05, 0.5)
                lastMono = t0
                val nowS = System.currentTimeMillis() / 1000.0
                try {
                    synchronized(stateLock) {
                        when (activityMode) {
                            ActivityMode.WALK -> tickWalkMode(nowS, dt)
                            ActivityMode.ROW -> tickRowMode(nowS, dt)
                            ActivityMode.BIKE -> tickBikeMode(nowS, dt)
                        }
                    }
                    emitSnapshot()
                } catch (_: Exception) {
                }
                val elapsedMs = (System.nanoTime() - t0) / 1_000_000L
                val sleepMs = 200L - elapsedMs
                if (sleepMs > 10L) delay(sleepMs)
            }
        }
    }

    fun shutdown() {
        tickJob?.cancel(); tickJob = null
        var stopBelt = false
        synchronized(stateLock) {
            if (activityMode == ActivityMode.WALK && rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                stopBelt = true
            }
            val activeLen = if (activityMode == ActivityMode.BIKE) cyclingSamples.size else walkSamples.size
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED) && activeLen >= 5) {
                runCatching {
                    val nowS = System.currentTimeMillis() / 1000.0
                    val savedFile: File
                    val actName: String
                    val startTs: Double
                    if (activityMode == ActivityMode.BIKE) {
                        closeLap(7)
                        val (s, nm) = buildCyclingSummary(nowS)
                        savedFile = FitEncoder.saveCyclingFitFile(s, activitiesDir)
                        actName = nm; startTs = s.startUnixTs
                    } else {
                        val (s, nm) = buildWalkOrRowSummary(nowS)
                        savedFile = FitEncoder.saveWalkFitFile(s, activitiesDir)
                        actName = nm; startTs = s.startUnixTs
                    }
                    recordSyncEntry(savedFile.name, false, actName, startTs, null, "Auto-saved on exit")
                    rideState = RideState.FINISHED
                    clearCheckpoint()
                }
            }
        }
        if (stopBelt) ble.sendTreadmillStop()
        ble.stop()
        scope.cancel()
    }

    // -----------------------------------------------------------------------
    // Settings & Persistence
    // -----------------------------------------------------------------------
    private fun loadSettings(): RiderSettings {
        if (!configFile.isFile) return RiderSettings()
        return runCatching {
            val j = JSONObject(configFile.readText())
            RiderSettings(
                weightKg = j.optDouble("weight_kg", 85.0),
                bikeWeightKg = j.optDouble("bike_weight_kg", 8.5),
                heightCm = j.optDouble("height_cm", 188.0),
                age = j.optInt("age", 32),
                sex = j.optString("sex", "male"),
                ftpWatts = j.optInt("ftp_watts", 230),
                maxHrBpm = j.optInt("max_hr_bpm", 190),
                sportMode = j.optString("sport_mode", "virtual"),
                resistanceMode = j.optString("resistance_mode", "level"),
                difficultyPct = j.optDouble("difficulty_pct", 50.0),
                baseLevel = j.optInt("base_level", 18),
                gradeSensitivity = j.optDouble("grade_sensitivity", 1.0),
                minLevel = j.optInt("min_level", 1),
                maxLevel = j.optInt("max_level", 32),
                rowBaseLevel = j.optInt("row_base_level", 1),
                rowAutoResistance = j.optBoolean("row_auto_resistance", false),
                autoLapKm = j.optDouble("auto_lap_km", 0.0),
                autoStart = j.optBoolean("auto_start", true),
                autoPause = j.optBoolean("auto_pause", true),
                autoPauseDelayS = j.optInt("auto_pause_delay_s", 8),
                preferredBike = j.optString("preferred_bike", ""),
                preferredTreadmill = j.optString("preferred_treadmill", ""),
                preferredRower = j.optString("preferred_rower", ""),
                preferredHr = j.optString("preferred_hr", "VENU 4"),
            ).sanitized()
        }.getOrDefault(RiderSettings())
    }

    private fun saveSettingsFile() {
        runCatching {
            val s = settings
            val j = JSONObject()
                .put("weight_kg", s.weightKg)
                .put("bike_weight_kg", s.bikeWeightKg)
                .put("height_cm", s.heightCm)
                .put("age", s.age)
                .put("sex", s.sex)
                .put("ftp_watts", s.ftpWatts)
                .put("max_hr_bpm", s.maxHrBpm)
                .put("sport_mode", s.sportMode)
                .put("resistance_mode", s.resistanceMode)
                .put("difficulty_pct", s.difficultyPct)
                .put("base_level", s.baseLevel)
                .put("grade_sensitivity", s.gradeSensitivity)
                .put("min_level", s.minLevel)
                .put("max_level", s.maxLevel)
                .put("row_base_level", s.rowBaseLevel)
                .put("row_auto_resistance", s.rowAutoResistance)
                .put("auto_lap_km", s.autoLapKm)
                .put("auto_start", s.autoStart)
                .put("auto_pause", s.autoPause)
                .put("auto_pause_delay_s", s.autoPauseDelayS)
                .put("preferred_bike", s.preferredBike)
                .put("preferred_treadmill", s.preferredTreadmill)
                .put("preferred_rower", s.preferredRower)
                .put("preferred_hr", s.preferredHr)
            configFile.writeText(j.toString(2))
        }
    }

    fun updateSettings(transform: (RiderSettings) -> RiderSettings) {
        var needRowCtrl = false
        synchronized(stateLock) {
            val prevAuto = settings.rowAutoResistance
            settings = transform(settings).sanitized()
            saveSettingsFile()
            if (activityMode == ActivityMode.BIKE) {
                recomputeTargetResistance(forceBle = true)
            } else if (activityMode == ActivityMode.ROW && settings.rowAutoResistance) {
                recomputeRowerResistance(forceBle = true)
                needRowCtrl = !prevAuto
            }
        }
        if (needRowCtrl) ble.requestRowerControl()
        emitSnapshot()
    }

    // -----------------------------------------------------------------------
    // Mode, BLE & Route Actions
    // -----------------------------------------------------------------------
    fun setActivityMode(mode: ActivityMode): String? {
        var needDisconnect = false
        synchronized(stateLock) {
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                return "Stop the active workout before switching mode"
            }
            if (activityMode != mode) needDisconnect = true
            activityMode = mode
            rideState = RideState.IDLE
            autoPaused = false
            inactiveSinceTs = null; activeSinceTs = null
            speedKmh = 0.0; powerWatts = 0; cadenceRpm = 0
            sessionElapsedS = 0.0; sessionTimerS = 0.0; sessionDistanceM = 0.0
            sessionCaloriesKcal = 0.0; sessionAscentM = 0.0; sessionDescentM = 0.0; sessionWorkJ = 0.0
            walkStepsTotal = 0.0; walkCadenceSpm = 0
            rowSpm = 0; rowStrokesTotal = 0.0; rowSplit500mS = null; rowBestSplit500mS = null
            resetLiveAnalytics()
            lastEvent = "Switched mode to ${mode.label}"
        }
        if (needDisconnect) ble.disconnectEquipment(restartScan = true)
        emitSnapshot()
        return null
    }

    fun connectBleDevice(isHr: Boolean, address: String) {
        val ident = ble.getDeviceIdentifier(address)
        if (!ident.isNullOrBlank()) {
            updateSettings { s ->
                if (isHr) s.copy(preferredHr = ident.take(60))
                else s.withPreferredEquipment(activityMode, ident)
            }
        }
        if (isHr) ble.connectHr(address) else ble.connectEquipment(address)
        emitSnapshot()
    }

    fun clearPreferredBle(isHr: Boolean) {
        updateSettings { s ->
            if (isHr) s.copy(preferredHr = "") else s.withPreferredEquipment(activityMode, "")
        }
    }

    fun setRoute(model: RouteModel): String? {
        synchronized(stateLock) {
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                return "Stop the active ride before loading a new route"
            }
            route = model
            routeDistM = 0.0
            routeReversed = false
            manualOffset = 0
            val p0 = model.sampleAtDistance(0.0)
            lat = p0.lat; lon = p0.lon; elevM = p0.elevM; bearingDeg = p0.bearingDeg; gradePct = p0.gradePct
            lastElevM = elevM
            if (rideState == RideState.FINISHED) rideState = RideState.IDLE
            recomputeTargetResistance(forceBle = false)
            lastEvent = "Route loaded: ${model.name} (${"%.1f".format(model.totalDistanceM / 1000.0)} km, +${model.totalAscentM.roundToInt()}m)"
        }
        emitSnapshot()
        return null
    }

    fun clearRoute(): String? {
        synchronized(stateLock) {
            if (rideState == RideState.RIDING) return "Pause or stop the ride before clearing route"
            route = null; routeDistM = 0.0; routeReversed = false; gradePct = 0.0; effectiveGradePct = 0.0
            if (rideState in listOf(RideState.PAUSED, RideState.FINISHED)) rideState = RideState.IDLE
            lastEvent = "Route cleared"
        }
        emitSnapshot()
        return null
    }

    fun loadDemoRoute() {
        setRoute(RouteGeometry.generateOfflineDemoRoute())
    }

    suspend fun buildP2PRoute(waypoints: List<Pair<Double, Double>>, roundTrip: Boolean): Result<RouteModel> =
        withContext(Dispatchers.IO) {
            runCatching {
                require(waypoints.size >= 2) { "Tap at least 2 points (A and B) on the map" }
                val wps = if (roundTrip) waypoints + waypoints.dropLast(1).reversed() else waypoints
                val raw = routeRepo.fetchCyclingRoute(wps)
                val prelim = RouteGeometry.buildRouteModel(raw, "Custom Route", "p2p")
                val named = prelim.copy(name = "Route (${"%.1f".format(prelim.totalDistanceM / 1000.0)} km)")
                setRoute(named)?.let { throw RuntimeException(it) }
                named
            }
        }

    suspend fun buildDistanceRoute(lat: Double, lon: Double, targetKm: Double, style: String, seed: Long? = null): Result<RouteModel> =
        withContext(Dispatchers.IO) {
            runCatching {
                val model = routeRepo.generateRouteByDistance(lat, lon, targetKm, style, seed)
                setRoute(model)?.let { throw RuntimeException(it) }
                model
            }
        }

    suspend fun importGpxText(gpxText: String, fallbackName: String): Result<RouteModel> =
        withContext(Dispatchers.IO) {
            runCatching {
                val model = routeRepo.parseGpxToRoute(gpxText, fallbackName)
                setRoute(model)?.let { throw RuntimeException(it) }
                routeRepo.saveRoute(model)
                cachedSavedRoutes = routeRepo.listSavedRoutes()
                emitSnapshot()
                model
            }
        }

    suspend fun geocode(query: String): List<GeocodeResult> = withContext(Dispatchers.IO) {
        runCatching { routeRepo.geocodeNominatim(query) }.getOrDefault(emptyList())
    }

    fun saveCurrentRoute(customName: String? = null): String? {
        val cur = synchronized(stateLock) { route } ?: return "No route loaded"
        routeRepo.saveRoute(cur, customName)
        if (!customName.isNullOrBlank()) {
            synchronized(stateLock) { route = cur.copy(name = customName.trim().take(60)) }
        }
        cachedSavedRoutes = routeRepo.listSavedRoutes()
        lastEvent = "Saved route: ${customName?.takeIf { it.isNotBlank() } ?: cur.name}"
        emitSnapshot()
        return null
    }

    fun loadSavedRoute(filename: String): String? {
        return try {
            val model = routeRepo.loadSavedRoute(filename)
            setRoute(model)
        } catch (e: Exception) {
            e.message ?: "Failed to load route"
        }
    }

    fun deleteSavedRoute(filename: String) {
        routeRepo.deleteSavedRoute(filename)
        cachedSavedRoutes = routeRepo.listSavedRoutes()
        emitSnapshot()
    }

    // -----------------------------------------------------------------------
    // Workout Controls (Start/Pause/Stop, Resistance, Walk Speed/Incline)
    // -----------------------------------------------------------------------
    fun adjustResistanceOffset(delta: Int, reset: Boolean = false): Int {
        val lvl: Int
        synchronized(stateLock) {
            manualOffset = if (reset) 0 else (manualOffset + delta).coerceIn(-31, 31)
            if (activityMode == ActivityMode.BIKE) recomputeTargetResistance(forceBle = true)
            lvl = targetLevel
            lastEvent = "Resistance Lvl $targetLevel (offset ${if (manualOffset >= 0) "+" else ""}$manualOffset)"
        }
        emitSnapshot()
        return lvl
    }

    fun adjustWalkSpeed(delta: Double): Double {
        val target: Double
        synchronized(stateLock) {
            target = ((walkTargetSpeedKmh + delta).coerceIn(ble.walkTel.minSpeedKmh, ble.walkTel.maxSpeedKmh) * 10.0).roundToInt() / 10.0
            walkTargetSpeedKmh = target
            ble.sendTreadmillSpeed(target)
            lastEvent = "Treadmill speed: ${"%.1f".format(target)} km/h"
        }
        emitSnapshot()
        return target
    }

    fun adjustWalkIncline(delta: Double): Double {
        val target: Double
        synchronized(stateLock) {
            target = ((walkTargetInclinePct + delta).coerceIn(ble.walkTel.minInclinePct, ble.walkTel.maxInclinePct) * 10.0).roundToInt() / 10.0
            walkTargetInclinePct = target
            ble.sendTreadmillIncline(target)
            lastEvent = "Treadmill incline: ${"%.1f".format(target)}%"
        }
        emitSnapshot()
        return target
    }

    fun setBikeSubmode(submode: String): String? {
        if (submode !in listOf("route", "workout")) return "Invalid bike submode"
        synchronized(stateLock) {
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                return "Stop the active workout before switching between Route and Workout"
            }
            bikeSubmode = submode
            workoutStepIdx = 0
            workoutStepOffsetS = 0.0
            workoutCompleted = false
            if (submode == "workout") {
                gradePct = 0.0
                effectiveGradePct = 0.0
                if (structuredWorkout == null) {
                    structuredWorkout = StructuredWorkoutGenerator.generate(40, "moderate", null, settings)
                }
                recomputeTargetResistance(forceBle = true)
                lastEvent = "Workout ready: ${structuredWorkout?.name}"
            } else {
                recomputeTargetResistance(forceBle = true)
                lastEvent = "Switched to Route mode"
            }
        }
        emitSnapshot()
        return null
    }

    fun generateWorkout(durationMin: Int, intensity: String, targetKcal: Int?, style: String = "classic"): Result<StructuredWorkout> {
        synchronized(stateLock) {
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                return Result.failure(IllegalStateException("Stop the active workout before generating a new routine"))
            }
            val wo = StructuredWorkoutGenerator.generate(durationMin, intensity, targetKcal, settings, style)
            structuredWorkout = wo
            bikeSubmode = "workout"
            workoutStepIdx = 0
            workoutStepOffsetS = 0.0
            workoutCompleted = false
            manualOffset = 0
            gradePct = 0.0
            effectiveGradePct = 0.0
            recomputeTargetResistance(forceBle = true)
            lastEvent = "Generated routine: ${wo.name} (~${wo.estKcal} kcal)"
            emitSnapshot()
            return Result.success(wo)
        }
    }

    fun skipWorkoutStep(): String? {
        val msg = synchronized(stateLock) {
            val wo = structuredWorkout
            if (activityMode != ActivityMode.BIKE || bikeSubmode != "workout" || wo == null ||
                rideState !in listOf(RideState.RIDING, RideState.PAUSED)
            ) return "No active structured workout"
            val woT = sessionTimerS + workoutStepOffsetS
            val pos = wo.stepAt(woT)
            if (pos.index + 1 >= wo.steps.size) {
                workoutCompleted = true
                lastEvent = "Workout complete! Cool down or press Stop to save."
                "Workout complete! Press Stop to save."
            } else {
                val acc = wo.steps.take(pos.index + 1).sumOf { it.durationS }.toDouble()
                workoutStepOffsetS = acc - sessionTimerS
                workoutStepIdx = pos.index + 1
                closeLap(0)
                recomputeTargetResistance(forceBle = true)
                val nxt = wo.steps[pos.index + 1]
                lastEvent = "Skipped to: ${nxt.name} (${nxt.targetWatts}W · Lvl ${nxt.targetLevel})"
                "Skipped to ${nxt.name}"
            }
        }
        emitSnapshot()
        return msg
    }

    fun setRowSubmode(submode: String): String? {
        if (submode !in listOf("free", "workout")) return "Invalid row submode"
        synchronized(stateLock) {
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                return "Stop the active workout before switching between Free Row and Workout"
            }
            rowSubmode = submode
            rowWoStepIdx = 0
            rowWoStepOffsetS = 0.0
            rowWoCompleted = false
            if (submode == "workout") {
                if (rowStructuredWorkout == null) {
                    rowStructuredWorkout = StructuredWorkoutGenerator.generateRowing(25, "moderate", null, settings)
                }
                recomputeRowerResistance(forceBle = true)
                lastEvent = "Row workout ready: ${rowStructuredWorkout?.name}"
            } else {
                lastEvent = "Switched to Free Row mode"
            }
        }
        emitSnapshot()
        return null
    }

    fun generateRowWorkout(durationMin: Int, intensity: String, targetKcal: Int?, style: String = "classic"): Result<StructuredWorkout> {
        synchronized(stateLock) {
            if (rideState in listOf(RideState.RIDING, RideState.PAUSED)) {
                return Result.failure(IllegalStateException("Stop the active workout before generating a new routine"))
            }
            val wo = StructuredWorkoutGenerator.generateRowing(durationMin, intensity, targetKcal, settings, style)
            rowStructuredWorkout = wo
            rowSubmode = "workout"
            rowWoStepIdx = 0
            rowWoStepOffsetS = 0.0
            rowWoCompleted = false
            rowManualOffset = 0
            recomputeRowerResistance(forceBle = true)
            lastEvent = "Generated row routine: ${wo.name} (~${wo.estKcal} kcal)"
            emitSnapshot()
            return Result.success(wo)
        }
    }

    fun skipRowWorkoutStep(): String? {
        val msg = synchronized(stateLock) {
            val wo = rowStructuredWorkout
            if (activityMode != ActivityMode.ROW || rowSubmode != "workout" || wo == null ||
                rideState !in listOf(RideState.RIDING, RideState.PAUSED)
            ) return "No active rowing workout"
            val woT = sessionTimerS + rowWoStepOffsetS
            val pos = wo.stepAt(woT)
            if (pos.index + 1 >= wo.steps.size) {
                rowWoCompleted = true
                lastEvent = "Rowing workout complete! Cool down or press Stop to save."
                "Rowing workout complete!"
            } else {
                rowWoStepOffsetS += pos.stepRemainingS + 0.05
                rowWoStepIdx = pos.index + 1
                if (walkSamples.isNotEmpty()) closeWalkLap(2)
                recomputeRowerResistance(forceBle = true)
                val nxt = wo.steps[pos.index + 1]
                "Skipped to: ${nxt.name} (${nxt.targetWatts}W · ${nxt.targetCadenceRpm} spm · Lvl ${nxt.targetLevel})"
            }
        }
        emitSnapshot()
        return msg
    }

    fun adjustRowResistance(delta: Int, reset: Boolean = false): Int? {
        val target: Int?
        synchronized(stateLock) {
            if (!settings.rowAutoResistance) {
                lastEvent = "Enable experimental Rower Auto-Resistance in Setup first"
                return null
            }
            if (rowSubmode == "workout" && rowStructuredWorkout != null) {
                rowManualOffset = if (reset) 0 else (rowManualOffset + delta).coerceIn(-10, 10)
                recomputeRowerResistance(forceBle = true)
                target = rowTargetLevel
                lastEvent = "Rower resistance offset: ${if (rowManualOffset >= 0) "+" else ""}$rowManualOffset (Lvl $rowTargetLevel)"
            } else {
                rowLevel = (rowLevel + delta).coerceIn(1, rowMaxLevel)
                rowTargetLevel = rowLevel
                ble.applyRowerResistance(rowLevel, rowMaxLevel, force = true)
                target = rowLevel
                lastEvent = "Rower target resistance: Lvl $rowLevel"
            }
        }
        emitSnapshot()
        return target
    }

    private fun recomputeRowerResistance(forceBle: Boolean) {
        if (activityMode != ActivityMode.ROW) return
        val tgt = if (rowSubmode == "workout" && rowStructuredWorkout != null) {
            val woT = sessionTimerS + rowWoStepOffsetS
            (rowStructuredWorkout!!.stepAt(woT).step.targetLevel + rowManualOffset).coerceIn(1, rowMaxLevel)
        } else {
            rowLevel.coerceIn(1, rowMaxLevel)
        }
        rowTargetLevel = tgt
        if (settings.rowAutoResistance && (rideState == RideState.RIDING || forceBle)) {
            ble.applyRowerResistance(tgt, rowMaxLevel, force = forceBle)
        }
    }

    private fun closeWalkLap(trigger: Int = 2) {
        val nowS = System.currentTimeMillis() / 1000.0
        val seg = if (walkLapStartIdx in walkSamples.indices) walkSamples.subList(walkLapStartIdx, walkSamples.size) else emptyList()
        val timerS = max(1.0, sessionTimerS - walkLapStartTimerS)
        val elapsedS = max(timerS, nowS - (if (walkLapStartTs > 0.0) walkLapStartTs else sessionStartTs.takeIf { it > 0.0 } ?: nowS))
        val distM = max(0.0, sessionDistanceM - walkLapStartDistM)
        val kcal = max(0, (sessionCaloriesKcal - walkLapStartKcal).roundToInt())
        val strokes = max(0, (rowStrokesTotal - walkLapStartStrokes).roundToInt())
        val hrs = seg.mapNotNull { it.heartRateBpm }
        val cads = seg.mapNotNull { it.cadenceSpm?.takeIf { c -> c > 0 } }
        val pwrs = seg.mapNotNull { it.powerWatts }
        val spds = seg.map { it.speedKmh / 3.6 }
        val avgSpd = if (timerS > 0.0) distM / timerS else 0.0
        walkLaps.add(
            WalkLapSummary(
                startUnixTs = if (walkLapStartTs > 0.0) walkLapStartTs else sessionStartTs.takeIf { it > 0.0 } ?: (nowS - timerS),
                endUnixTs = nowS,
                elapsedS = elapsedS,
                timerS = timerS,
                distanceM = distM,
                caloriesKcal = kcal,
                totalStrides = strokes,
                avgSpeedMps = avgSpd,
                maxSpeedMps = spds.maxOrNull() ?: avgSpd,
                avgHr = hrs.takeIf { it.isNotEmpty() }?.average()?.roundToInt(),
                maxHr = hrs.maxOrNull(),
                avgCadence = cads.takeIf { it.isNotEmpty() }?.average()?.roundToInt(),
                maxCadence = cads.maxOrNull(),
                avgPower = pwrs.takeIf { it.isNotEmpty() }?.average()?.roundToInt(),
                maxPower = pwrs.maxOrNull(),
                lapTrigger = trigger,
            )
        )
        walkLapStartIdx = walkSamples.size
        walkLapStartTs = nowS
        walkLapStartTimerS = sessionTimerS
        walkLapStartDistM = sessionDistanceM
        walkLapStartKcal = sessionCaloriesKcal
        walkLapStartStrokes = rowStrokesTotal
    }

    fun startOrResume(auto: Boolean = false): String? {
        var newState: RideState? = null
        synchronized(stateLock) {
            val nowS = System.currentTimeMillis() / 1000.0
            if (rideState == RideState.IDLE || rideState == RideState.FINISHED) {
                if (activityMode == ActivityMode.BIKE) {
                    if (bikeSubmode == "workout" && structuredWorkout == null) {
                        return "Generate a structured workout first"
                    }
                    if (bikeSubmode != "workout" && route == null) {
                        return "Create, generate, or import a route first"
                    }
                } else if (activityMode == ActivityMode.ROW && rowSubmode == "workout" && rowStructuredWorkout == null) {
                    return "Generate a rowing workout first"
                }
                sessionStartTs = nowS
                sessionElapsedS = 0.0; sessionTimerS = 0.0; sessionDistanceM = 0.0; routeDistM = 0.0; routeReversed = false
                sessionCaloriesKcal = 0.0; sessionAscentM = 0.0; sessionDescentM = 0.0; sessionWorkJ = 0.0
                cyclingSamples.clear(); walkSamples.clear(); laps.clear(); walkLaps.clear(); pauseEvents.clear()
                walkLapStartIdx = 0; walkLapStartTs = nowS; walkLapStartTimerS = 0.0
                walkLapStartDistM = 0.0; walkLapStartKcal = 0.0; walkLapStartStrokes = 0.0
                lastRecordSec = -1; lastNativePowerW = 0; lastNativePowerTs = 0.0
                walkStepsTotal = 0.0; rowStrokesTotal = 0.0; rowBestSplit500mS = null
                walkDistTracker.reset(ble.walkTel.nativeDistanceM)
                walkStepsTracker.reset(ble.walkTel.nativeSteps)
                rowDistTracker.reset(ble.rowTel.nativeDistanceM)
                rowStrokesTracker.reset(ble.rowTel.nativeStrokes)
                resetLiveAnalytics()
                autoPaused = false; inactiveSinceTs = null; activeSinceTs = null
                postRideSummary = null
                workoutStepIdx = 0; workoutStepOffsetS = 0.0; workoutCompleted = false

                if (activityMode == ActivityMode.BIKE) {
                    manualOffset = 0
                    if (bikeSubmode == "workout" && structuredWorkout != null) {
                        val wo = structuredWorkout!!
                        gradePct = 0.0; effectiveGradePct = 0.0
                        targetLevel = wo.stepAt(0.0).step.targetLevel
                        lapStartIdx = 0; lapStartTs = nowS; lapStartTimerS = 0.0; lapStartDistM = 0.0
                        lapStartKcal = 0.0; lapStartAsc = 0.0; lapStartDesc = 0.0; lapStartWorkJ = 0.0
                        nextAutoLapM = 1e12
                        lastEvent = "${if (auto) "Auto-started" else "Workout started"}: ${wo.name}"
                    } else if (route != null) {
                        val p0 = route!!.sampleAtDistance(0.0)
                        lat = p0.lat; lon = p0.lon; elevM = p0.elevM; bearingDeg = p0.bearingDeg; gradePct = p0.gradePct
                        lastElevM = elevM
                        lapStartIdx = 0; lapStartTs = nowS; lapStartTimerS = 0.0; lapStartDistM = 0.0
                        lapStartKcal = 0.0; lapStartAsc = 0.0; lapStartDesc = 0.0; lapStartWorkJ = 0.0
                        nextAutoLapM = if (settings.autoLapKm > 0.0) settings.autoLapKm * 1000.0 else 1e12
                        lastEvent = "${if (auto) "Auto-started" else "Ride started"}: ${route!!.name}"
                    }
                } else if (activityMode == ActivityMode.WALK) {
                    if (auto && speedKmh >= 0.4) {
                        walkTargetSpeedKmh = (speedKmh * 10.0).roundToInt() / 10.0
                    } else {
                        ble.sendTreadmillStart()
                        ble.sendTreadmillSpeed(walkTargetSpeedKmh)
                    }
                    lastEvent = "${if (auto) "Auto-started" else "Started"} Virtual Walk"
                } else {
                    rowManualOffset = 0; rowWoStepIdx = 0; rowWoStepOffsetS = 0.0; rowWoCompleted = false
                    if (rowSubmode == "workout" && rowStructuredWorkout != null) {
                        val st0 = rowStructuredWorkout!!.stepAt(0.0).step
                        rowTargetLevel = st0.targetLevel
                        if (settings.rowAutoResistance) {
                            ble.requestRowerControl()
                            ble.applyRowerResistance(st0.targetLevel, rowMaxLevel, force = true)
                        }
                        lastEvent = "${if (auto) "Auto-started" else "Row workout started"}: ${rowStructuredWorkout!!.name}"
                    } else {
                        lastEvent = if (auto) "Auto-started Indoor Rowing" else "Indoor Rowing started"
                    }
                }
                rideState = RideState.RIDING
                newState = rideState
            } else if (rideState == RideState.PAUSED) {
                pauseEvents.add(nowS to 0)
                if (activityMode == ActivityMode.WALK && !auto) ble.sendTreadmillStart()
                rideState = RideState.RIDING
                autoPaused = false
                inactiveSinceTs = null
                lastEvent = if (auto) "Auto-resumed" else "Workout resumed"
                newState = rideState
            }
        }
        newState?.let { onRideStateChanged?.invoke(it) }
        emitSnapshot()
        return null
    }

    fun pause(auto: Boolean = false) {
        var changed = false
        synchronized(stateLock) {
            if (rideState == RideState.RIDING) {
                pauseEvents.add((System.currentTimeMillis() / 1000.0) to 4)
                if (activityMode == ActivityMode.WALK && !auto) ble.sendTreadmillPause()
                rideState = RideState.PAUSED
                autoPaused = auto
                inactiveSinceTs = null
                lastEvent = if (auto) "Auto-paused (waiting for movement)" else "Workout paused"
                changed = true
            }
        }
        if (changed) onRideStateChanged?.invoke(RideState.PAUSED)
        emitSnapshot()
    }

    fun dismissSummary() {
        synchronized(stateLock) { postRideSummary = null }
        emitSnapshot()
    }

    fun discardWorkout(): Boolean {
        var discarded = false
        synchronized(stateLock) {
            if (rideState !in listOf(RideState.RIDING, RideState.PAUSED)) return false
            val mode = activityMode
            if (mode == ActivityMode.WALK) ble.sendTreadmillStop()
            rideState = RideState.IDLE
            autoPaused = false
            inactiveSinceTs = null
            activeSinceTs = null
            sessionElapsedS = 0.0
            sessionTimerS = 0.0
            sessionDistanceM = 0.0
            routeDistM = 0.0
            routeReversed = false
            sessionCaloriesKcal = 0.0
            sessionAscentM = 0.0
            sessionDescentM = 0.0
            sessionWorkJ = 0.0
            cyclingSamples.clear()
            walkSamples.clear()
            laps.clear()
            walkLaps.clear()
            pauseEvents.clear()
            rowWoStepIdx = 0; rowWoStepOffsetS = 0.0; rowWoCompleted = false; rowManualOffset = 0
            lastRecordSec = -1
            walkStepsTotal = 0.0
            rowStrokesTotal = 0.0
            rowBestSplit500mS = null
            walkDistTracker.reset(ble.walkTel.nativeDistanceM)
            walkStepsTracker.reset(ble.walkTel.nativeSteps)
            rowDistTracker.reset(ble.rowTel.nativeDistanceM)
            rowStrokesTracker.reset(ble.rowTel.nativeStrokes)
            resetLiveAnalytics()
            workoutStepIdx = 0
            workoutStepOffsetS = 0.0
            workoutCompleted = false
            postRideSummary = null
            if (mode == ActivityMode.BIKE && route != null) {
                val p0 = route!!.sampleAtDistance(0.0)
                lat = p0.lat; lon = p0.lon; elevM = p0.elevM; bearingDeg = p0.bearingDeg; gradePct = p0.gradePct
                lastElevM = elevM
            }
            clearCheckpoint()
            lastEvent = "Workout discarded (not saved)"
            discarded = true
        }
        if (discarded) {
            onRideStateChanged?.invoke(RideState.IDLE)
            emitSnapshot()
        }
        return discarded
    }

    suspend fun stopAndSave(uploadToGarmin: Boolean = true): PostRideSummary? = withContext(Dispatchers.IO) {
        if (uploadToGarmin && garmin.isAuthenticated) {
            garmin.resolveWatchProfile()
        }
        val mode: ActivityMode
        val fitFile: File
        val actName: String
        val startTs: Double
        val sumDistM: Double
        val sumTimerS: Double
        val sumAscM: Double
        val sumDescM: Double
        val sumKcal: Int
        val sumWorkJ: Int
        val sumSteps: Int
        val avgPwr: Int
        val npW: Int
        val avgHr: Int?
        val maxHr: Int?
        val avgCad: Int

        synchronized(stateLock) {
            if (rideState !in listOf(RideState.RIDING, RideState.PAUSED)) return@withContext null
            val nowS = System.currentTimeMillis() / 1000.0
            mode = activityMode
            if (mode == ActivityMode.WALK) ble.sendTreadmillStop()
            if (mode == ActivityMode.BIKE) closeLap(7)
            else if (mode == ActivityMode.ROW && rowSubmode == "workout") closeWalkLap(7)
            rideState = RideState.FINISHED
            autoPaused = false; inactiveSinceTs = null; activeSinceTs = null

            if (mode == ActivityMode.BIKE) {
                val (summary, nm) = buildCyclingSummary(nowS)
                fitFile = FitEncoder.saveCyclingFitFile(summary, activitiesDir)
                actName = nm; startTs = summary.startUnixTs
                sumDistM = summary.totalDistanceM; sumTimerS = summary.totalTimerS
                sumAscM = summary.totalAscentM; sumDescM = summary.totalDescentM
                sumKcal = summary.totalCaloriesKcal; sumWorkJ = summary.totalWorkJoules; sumSteps = 0
                val pwrs = summary.samples.mapNotNull { it.powerWatts }
                val hrs = summary.samples.mapNotNull { it.heartRateBpm }
                val cads = summary.samples.mapNotNull { it.cadenceRpm }.filter { it > 0 }
                avgPwr = if (pwrs.isNotEmpty()) pwrs.average().roundToInt() else 0
                npW = Physiology.computeNormalizedPower(pwrs) ?: 0
                avgHr = if (hrs.isNotEmpty()) hrs.average().roundToInt() else null
                maxHr = hrs.maxOrNull()
                avgCad = if (cads.isNotEmpty()) cads.average().roundToInt() else 0
            } else {
                val (summary, nm) = buildWalkOrRowSummary(nowS)
                fitFile = FitEncoder.saveWalkFitFile(summary, activitiesDir)
                actName = nm; startTs = summary.startUnixTs
                sumDistM = summary.totalDistanceM; sumTimerS = summary.totalTimerS
                sumAscM = summary.totalAscentM; sumDescM = summary.totalDescentM
                sumKcal = summary.totalCaloriesKcal; sumWorkJ = summary.totalWorkJoules
                sumSteps = summary.totalSteps
                val pwrs = summary.samples.mapNotNull { it.powerWatts }
                val hrs = summary.samples.mapNotNull { it.heartRateBpm }
                val cads = summary.samples.mapNotNull { it.cadenceSpm }.filter { it > 0 }
                avgPwr = if (pwrs.isNotEmpty()) pwrs.average().roundToInt() else 0
                npW = Physiology.computeNormalizedPower(pwrs) ?: 0
                avgHr = if (hrs.isNotEmpty()) hrs.average().roundToInt() else null
                maxHr = hrs.maxOrNull()
                avgCad = if (cads.isNotEmpty()) cads.average().roundToInt() else 0
            }
            clearCheckpoint()
            lastEvent = "Saved FIT: ${fitFile.name}"
        }
        onRideStateChanged?.invoke(RideState.FINISHED)
        recordSyncEntry(fitFile.name, false, actName, startTs)

        var uploaded = false
        var uploadMsg = "Saved locally"
        if (uploadToGarmin) {
            val res = garmin.uploadFitFile(fitFile, actName, startTs)
            uploaded = res.success || res.isDuplicate
            uploadMsg = res.message
            recordSyncEntry(fitFile.name, uploaded, actName, startTs, res.activityId, if (uploaded) "" else res.message)
        }

        cachedActivities = computeLocalActivities()
        if (mode == ActivityMode.BIKE) riderProfile = computeRiderPowerProfile()

        val summary = PostRideSummary(
            activityMode = mode,
            activityName = actName,
            fitFilename = fitFile.name,
            distanceKm = sumDistM / 1000.0,
            timerS = sumTimerS,
            avgSpeedKmh = if (sumTimerS > 0.0) (sumDistM / sumTimerS) * 3.6 else 0.0,
            avgPowerW = avgPwr,
            npWatts = npW,
            avgHrBpm = avgHr,
            maxHrBpm = maxHr,
            avgCadence = avgCad,
            ascentM = sumAscM.roundToInt(),
            descentM = sumDescM.roundToInt(),
            caloriesKcal = sumKcal,
            workKj = sumWorkJ / 1000.0,
            totalSteps = sumSteps,
            uploaded = uploaded,
            message = uploadMsg,
        )
        synchronized(stateLock) {
            postRideSummary = summary
            lastEvent = uploadMsg
        }
        emitSnapshot()
        summary
    }

    // -----------------------------------------------------------------------
    // Garmin Login & Activity History Queue
    // -----------------------------------------------------------------------
    suspend fun garminStartLogin(email: String, password: String): GarminLoginState =
        withContext(Dispatchers.IO) {
            val res = garmin.startLogin(email, password)
            emitSnapshot()
            res
        }

    suspend fun garminSubmitMfa(code: String): GarminLoginState =
        withContext(Dispatchers.IO) {
            val res = garmin.submitMfaCode(code)
            emitSnapshot()
            res
        }

    fun garminLogout() {
        garmin.logout()
        emitSnapshot()
    }

    suspend fun uploadActivityFile(filename: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val file = File(activitiesDir, File(filename).name)
        if (!file.isFile) return@withContext false to "FIT file not found"
        val prev = synchronized(stateLock) { syncManifest[file.name] }
        val meta = getCachedFitSummary(file)
        val actName = prev?.optString("activity_name")?.takeIf { it.isNotBlank() } ?: meta.activityName
        val startTs = prev?.optDouble("start_unix_ts", Double.NaN)?.takeIf { !it.isNaN() } ?: meta.startUnixTs
        if (garmin.isAuthenticated) garmin.resolveWatchProfile()
        val res = garmin.uploadFitFile(file, actName, startTs)
        val ok = res.success || res.isDuplicate
        recordSyncEntry(file.name, ok, actName, startTs, res.activityId, if (ok) "" else res.message)
        cachedActivities = computeLocalActivities()
        synchronized(stateLock) { lastEvent = res.message }
        emitSnapshot()
        ok to res.message
    }

    suspend fun syncAllUnsynced(): String = withContext(Dispatchers.IO) {
        if (!garmin.isAuthenticated) return@withContext "Sign in to Garmin Connect first"
        val targets = computeLocalActivities().filter { it.syncState == "unsynced" }.reversed()
        if (targets.isEmpty()) return@withContext "All tracked activities are already synced!"
        var up = 0; var dup = 0; var fail = 0
        for (item in targets) {
            val (ok, msg) = uploadActivityFile(item.filename)
            if (ok) {
                if ("Already on Garmin" in msg) dup++ else up++
            } else fail++
        }
        val msg = "Sync complete: $up uploaded, $dup already on Garmin, $fail failed"
        synchronized(stateLock) { lastEvent = msg }
        emitSnapshot()
        msg
    }

    fun refreshHistory() {
        scope.launch(Dispatchers.IO) {
            cachedActivities = computeLocalActivities()
            riderProfile = computeRiderPowerProfile()
            emitSnapshot()
        }
    }

    // -----------------------------------------------------------------------
    // 5 Hz Physics, Auto-Start/Auto-Pause, Resistance & 1 Hz Recording
    // -----------------------------------------------------------------------
    private fun recomputeTargetResistance(forceBle: Boolean) {
        val desiredClamped: Double
        if (bikeSubmode == "workout" && structuredWorkout != null) {
            val woT = sessionTimerS + workoutStepOffsetS
            val st = structuredWorkout!!.stepAt(woT).step
            effectiveGradePct = 0.0
            desiredClamped = (st.targetLevel + manualOffset).toDouble().coerceIn(settings.minLevel.toDouble(), settings.maxLevel.toDouble())
        } else {
            val (effG, d) = CyclingPhysics.desiredResistanceLevel(gradePct, settings, manualOffset)
            effectiveGradePct = effG
            desiredClamped = d
        }
        val liveBle = activityMode == ActivityMode.BIKE && ble.eqGattReady
        val refLvl = if (liveBle && ble.lastSentLevel > 0) ble.lastSentLevel else targetLevel
        val needChange = forceBle || abs(desiredClamped - refLvl) >= 0.85
        val candidateLvl = if (needChange) {
            desiredClamped.roundToInt().coerceIn(settings.minLevel, settings.maxLevel)
        } else refLvl

        if (rideState == RideState.RIDING || forceBle) {
            if (liveBle) {
                if (ble.applyAutoResistance(effectiveGradePct, candidateLvl, force = forceBle)) {
                    targetLevel = candidateLvl
                }
            } else if (needChange) {
                targetLevel = candidateLvl
            }
        } else if (needChange) {
            targetLevel = candidateLvl
        }
    }

    private fun handleAutoStartPause(nowS: Double, isActive: Boolean, isIdle: Boolean) {
        when {
            rideState == RideState.IDLE -> {
                if (settings.autoStart && isActive) {
                    if (activityMode == ActivityMode.BIKE) {
                        if (bikeSubmode == "workout" && structuredWorkout == null) {
                            activeSinceTs = null; return
                        }
                        if (bikeSubmode != "workout" && route == null) {
                            activeSinceTs = null; return
                        }
                    } else if (activityMode == ActivityMode.ROW && rowSubmode == "workout" && rowStructuredWorkout == null) {
                        activeSinceTs = null; return
                    }
                    if (activeSinceTs == null) activeSinceTs = nowS
                    else if ((nowS - activeSinceTs!!) >= 0.8) {
                        activeSinceTs = null
                        startOrResume(auto = true)
                    }
                } else activeSinceTs = null
            }
            rideState == RideState.RIDING -> {
                activeSinceTs = null
                if (settings.autoPause && isIdle) {
                    if (inactiveSinceTs == null) inactiveSinceTs = nowS
                    else if ((nowS - inactiveSinceTs!!) >= settings.autoPauseDelayS) {
                        inactiveSinceTs = null
                        pause(auto = true)
                    }
                } else inactiveSinceTs = null
            }
            rideState == RideState.PAUSED && autoPaused -> {
                if (isActive) {
                    inactiveSinceTs = null
                    startOrResume(auto = true)
                }
            }
        }
    }

    private fun tickBikeMode(nowS: Double, dt: Double) {
        val fresh = (nowS - ble.bikeTel.lastPacketTs) < 4.0
        if (fresh) {
            cadenceRpm = ble.bikeTel.cadenceRpm.roundToInt()
            val nativeP = ble.bikeTel.powerWatts
            powerWatts = when {
                nativeP != null && nativeP > 0 -> {
                    lastNativePowerW = nativeP; lastNativePowerTs = nowS; nativeP
                }
                nativeP != null && cadenceRpm < 15 -> 0
                nativeP != null && lastNativePowerW > 0 && (nowS - lastNativePowerTs) <= 2.0 -> lastNativePowerW
                cadenceRpm > 0 -> {
                    val lvl = ble.bikeTel.resistanceLevel ?: targetLevel
                    val maxL = max(15.0, settings.maxLevel.toDouble())
                    val frac = (lvl / maxL).coerceIn(0.0, 1.2)
                    val rpmRatio = cadenceRpm / 80.0
                    val baseW = 35.0 + 170.0 * frac + 420.0 * frac * frac
                    (baseW * rpmRatio.pow(1.2)).roundToInt()
                }
                else -> 0
            }
        } else {
            powerWatts = 0; cadenceRpm = 0
        }
        if ((nowS - hrLastTs) > 10.0) {
            hrBpm = if (fresh) ble.bikeTel.bikeHrBpm else null
        }

        recordPowerTick(nowS, powerWatts)
        handleAutoStartPause(nowS, isActive = (cadenceRpm >= 15 || powerWatts >= 20), isIdle = (cadenceRpm < 5 && powerWatts < 10 && speedKmh < 2.0))
        recomputeTargetResistance(forceBle = false)

        if (rideState == RideState.RIDING) {
            val totalMass = settings.weightKg + settings.bikeWeightKg
            val curV = speedKmh / 3.6
            val vMps = if (powerWatts == 0 && ble.bikeTel.instSpeedKmh > 0.5 && cadenceRpm > 0) {
                val targetV = ble.bikeTel.instSpeedKmh / 3.6
                val tau = if (targetV > curV) 3.5 else 5.0
                curV + (targetV - curV) * (1.0 - exp(-dt / tau))
            } else {
                CyclingPhysics.stepCyclingSpeedMps(curV, powerWatts.toDouble(), gradePct, dt, totalMass)
            }
            speedKmh = vMps * 3.6
            val ds = vMps * dt
            sessionElapsedS = nowS - sessionStartTs
            sessionTimerS += dt
            sessionDistanceM += ds
            sessionWorkJ += powerWatts * dt
            sessionCaloriesKcal += Physiology.computeCyclingKcalPerSec(
                powerWatts.toDouble(), hrBpm, settings.weightKg, settings.heightCm, settings.age, settings.sex
            ) * dt

            if (bikeSubmode == "workout" && structuredWorkout != null) {
                val wo = structuredWorkout!!
                val woT = sessionTimerS + workoutStepOffsetS
                val pos = wo.stepAt(woT)
                if (pos.index > workoutStepIdx) {
                    workoutStepIdx = pos.index
                    closeLap(2)
                    recomputeTargetResistance(forceBle = true)
                    lastEvent = "Next block: ${pos.step.name} (${pos.step.targetWatts}W · Lvl ${pos.step.targetLevel})"
                }
                if (woT >= wo.durationS && !workoutCompleted) {
                    workoutCompleted = true
                    closeLap(2)
                    lastEvent = "Structured workout complete! Cool down or press Stop to save."
                }
                gradePct = 0.0
            } else route?.let { r ->
                if (r.totalDistanceM > 1.0) {
                    val totD = r.totalDistanceM
                    if (!routeReversed) {
                        routeDistM += ds
                        if (routeDistM >= totD) {
                            val overflow = routeDistM - totD
                            if (r.isLoop) {
                                routeDistM = overflow % totD
                                lastEvent = "Completed route loop — continuing!"
                            } else {
                                routeReversed = true
                                routeDistM = max(0.0, totD - overflow)
                                lastEvent = "Reached destination — turning around (out & back)!"
                            }
                        }
                    } else {
                        routeDistM -= ds
                        if (routeDistM <= 0.0) {
                            routeReversed = false
                            routeDistM = min(totD, -routeDistM)
                            lastEvent = "Back at start — continuing!"
                        }
                    }
                    val samp = r.sampleAtDistance(routeDistM)
                    lat = samp.lat; lon = samp.lon; elevM = samp.elevM
                    bearingDeg = if (routeReversed) (samp.bearingDeg + 180.0) % 360.0 else samp.bearingDeg
                    gradePct = if (routeReversed) -samp.gradePct else samp.gradePct
                }
            }
            val de = elevM - lastElevM
            if (bikeSubmode != "workout" && abs(de) < 50.0) {
                if (de > 0) sessionAscentM += de else sessionDescentM += -de
            }
            lastElevM = elevM

            if (sessionDistanceM >= nextAutoLapM) {
                closeLap(2)
                nextAutoLapM += max(0.5, settings.autoLapKm) * 1000.0
            }

            val recSec = sessionTimerS.toInt()
            if (recSec > lastRecordSec) {
                lastRecordSec = recSec
                record1HzAnalytics(powerWatts)
                pushChartPoint()
                cyclingSamples.add(
                    CyclingRecordSample(
                        unixTimestamp = nowS, elapsedS = sessionTimerS, speedKmh = speedKmh,
                        distanceM = sessionDistanceM,
                        latitudeDeg = if (bikeSubmode == "workout") null else lat,
                        longitudeDeg = if (bikeSubmode == "workout") null else lon,
                        altitudeM = if (bikeSubmode == "workout") 80.0 else elevM,
                        gradePct = if (bikeSubmode == "workout") 0.0 else gradePct,
                        heartRateBpm = hrBpm,
                        cadenceRpm = if (ble.equipmentConnected.value) cadenceRpm else null,
                        powerWatts = powerWatts, resistanceLevel = ble.bikeTel.resistanceLevel ?: targetLevel,
                        caloriesKcal = sessionCaloriesKcal.roundToInt(),
                    )
                )
                maybeCheckpoint(nowS)
            }
        } else if (rideState == RideState.PAUSED) {
            speedKmh = 0.0
            sessionElapsedS = nowS - sessionStartTs
        } else {
            speedKmh = 0.0
        }
    }

    private fun tickWalkMode(nowS: Double, dt: Double) {
        val isRun = walkSport == "running"
        val fresh = (nowS - ble.walkTel.lastPacketTs) < 4.0
        val inc = if (fresh && ble.walkTel.inclinePct != null) ble.walkTel.inclinePct!! else walkTargetInclinePct
        if (fresh) {
            speedKmh = ble.walkTel.instSpeedKmh
            ble.walkTel.inclinePct?.let { walkTargetInclinePct = it }
        } else speedKmh = 0.0
        walkCadenceSpm = Physiology.estimateWalkCadenceSpm(speedKmh, settings.heightCm, isRun)
        powerWatts = if (fresh && ble.walkTel.nativePowerWatts != null) ble.walkTel.nativePowerWatts!!
        else Physiology.estimateTreadmillWatts(speedKmh, inc, settings.weightKg)
        if ((nowS - hrLastTs) > 10.0) hrBpm = if (fresh) ble.walkTel.treadmillHrBpm else null

        gradePct = walkTargetInclinePct
        cadenceRpm = walkCadenceSpm
        recordPowerTick(nowS, powerWatts)
        handleAutoStartPause(nowS, isActive = (speedKmh >= 0.4), isIdle = (speedKmh < 0.2))

        if (rideState == RideState.RIDING) {
            val dsInt = (speedKmh / 3.6) * dt
            sessionElapsedS = nowS - sessionStartTs
            sessionTimerS += dt
            val newDist = walkDistTracker.update(
                sessionDistanceM, dsInt, ble.walkTel.nativeDistanceM, nowS, speedKmh >= 0.3
            )
            val ds = max(0.0, newDist - sessionDistanceM)
            sessionDistanceM = newDist
            sessionWorkJ += powerWatts * dt
            if (walkTargetInclinePct > 0.0) sessionAscentM += ds * (walkTargetInclinePct / 100.0)
            walkStepsTotal = walkStepsTracker.update(
                walkStepsTotal, (walkCadenceSpm / 60.0) * dt, ble.walkTel.nativeSteps, nowS, speedKmh >= 0.3
            )
            sessionCaloriesKcal += Physiology.estimateWalkKcalPerSec(
                speedKmh, walkTargetInclinePct, settings.weightKg, hrBpm, settings.heightCm, isRun, settings.age, settings.sex
            ) * dt
            val recSec = sessionTimerS.toInt()
            if (recSec > lastRecordSec) {
                lastRecordSec = recSec
                record1HzAnalytics(powerWatts)
                pushChartPoint()
                walkSamples.add(
                    WalkRecordSample(
                        unixTimestamp = nowS, elapsedS = sessionTimerS, speedKmh = speedKmh,
                        distanceM = sessionDistanceM, inclinePct = walkTargetInclinePct,
                        altitudeM = 80.0 + sessionAscentM, heartRateBpm = hrBpm,
                        cadenceSpm = walkCadenceSpm.takeIf { it > 0 }, powerWatts = powerWatts,
                        caloriesKcal = sessionCaloriesKcal.roundToInt(), stepsTotal = walkStepsTotal.roundToInt(),
                    )
                )
                maybeCheckpoint(nowS)
            }
        } else if (rideState == RideState.PAUSED) {
            speedKmh = 0.0
            sessionElapsedS = nowS - sessionStartTs
        }
    }

    private fun tickRowMode(nowS: Double, dt: Double) {
        val fresh = (nowS - ble.rowTel.lastPacketTs) < 4.0
        if (fresh) {
            rowSpm = ble.rowTel.strokeRateSpm.roundToInt()
            ble.rowTel.nativeLevel?.let { rowLevel = it.coerceIn(1, rowMaxLevel) }
            rowSplit500mS = ble.rowTel.instPace500mS
            powerWatts = ble.rowTel.instPowerWatts
                ?: Physiology.estimateRowingPowerWatts(rowSplit500mS, rowSpm.toDouble(), rowLevel, rowMaxLevel)
            if (rowSplit500mS != null && rowSplit500mS!! > 0.0) {
                speedKmh = (500.0 / rowSplit500mS!!) * 3.6
            } else if (powerWatts > 1) {
                val vMps = (powerWatts / 2.80).pow(1.0 / 3.0)
                rowSplit500mS = 500.0 / vMps
                speedKmh = vMps * 3.6
            } else speedKmh = 0.0
        } else {
            rowSpm = 0; powerWatts = 0; rowSplit500mS = null; speedKmh = 0.0
        }
        if ((nowS - hrLastTs) > 10.0) hrBpm = if (fresh) ble.rowTel.rowerHrBpm else null

        cadenceRpm = rowSpm
        targetLevel = rowLevel
        recordPowerTick(nowS, powerWatts)
        handleAutoStartPause(nowS, isActive = (rowSpm >= 4), isIdle = (rowSpm < 2 && powerWatts < 5))

        if (rideState == RideState.RIDING) {
            val dsInt = (speedKmh / 3.6) * dt
            sessionElapsedS = nowS - sessionStartTs
            sessionTimerS += dt
            sessionDistanceM = rowDistTracker.update(
                sessionDistanceM, dsInt, ble.rowTel.nativeDistanceM, nowS, rowSpm >= 4 || speedKmh >= 0.5
            )
            sessionWorkJ += powerWatts * dt
            rowStrokesTotal = rowStrokesTracker.update(
                rowStrokesTotal, (rowSpm / 60.0) * dt, ble.rowTel.nativeStrokes, nowS, rowSpm >= 4
            )
            rowSplit500mS?.takeIf { it in 50.0..400.0 }?.let { sp ->
                if (rowBestSplit500mS == null || sp < rowBestSplit500mS!!) rowBestSplit500mS = sp
            }
            if (rowSubmode == "workout" && rowStructuredWorkout != null) {
                val wo = rowStructuredWorkout!!
                val woT = sessionTimerS + rowWoStepOffsetS
                val pos = wo.stepAt(woT)
                if (pos.index > rowWoStepIdx) {
                    rowWoStepIdx = pos.index
                    closeWalkLap(2)
                    recomputeRowerResistance(forceBle = true)
                    lastEvent = "Next row block: ${pos.step.name} (${pos.step.targetWatts}W · ${pos.step.targetCadenceRpm} spm · Lvl ${pos.step.targetLevel})"
                }
                if (woT >= wo.durationS && !rowWoCompleted) {
                    rowWoCompleted = true
                    closeWalkLap(2)
                    lastEvent = "Rowing workout complete! Cool down or press Stop to save."
                }
            }
            sessionCaloriesKcal += Physiology.estimateRowingKcalPerSec(
                powerWatts, rowSpm.toDouble(), settings.weightKg, hrBpm, settings.heightCm, settings.age, settings.sex
            ) * dt
            val recSec = sessionTimerS.toInt()
            if (recSec > lastRecordSec) {
                lastRecordSec = recSec
                record1HzAnalytics(powerWatts)
                pushChartPoint()
                walkSamples.add(
                    WalkRecordSample(
                        unixTimestamp = nowS, elapsedS = sessionTimerS, speedKmh = speedKmh,
                        distanceM = sessionDistanceM, altitudeM = 80.0, heartRateBpm = hrBpm,
                        cadenceSpm = rowSpm.takeIf { it > 0 }, powerWatts = powerWatts,
                        resistanceLevel = rowLevel, caloriesKcal = sessionCaloriesKcal.roundToInt(),
                        stepsTotal = rowStrokesTotal.roundToInt(),
                    )
                )
                maybeCheckpoint(nowS)
            }
        } else if (rideState == RideState.PAUSED) {
            speedKmh = 0.0
            sessionElapsedS = nowS - sessionStartTs
        }
    }

    // -----------------------------------------------------------------------
    // Helpers: Analytics, Laps, Checkpoints, History & Rider Calibration
    // -----------------------------------------------------------------------
    private fun resetLiveAnalytics() {
        powerTicks.clear(); npWin30.clear(); npWin30Sum = 0.0
        npFourthSum = 0.0; npFourthCount = 0; pwr1HzSum = 0.0; pwr1HzCount = 0
        chartHistory.clear()
    }

    private fun recordPowerTick(nowS: Double, watts: Int) {
        if (powerTicks.size >= 60) powerTicks.removeFirst()
        powerTicks.addLast(nowS to watts)
    }

    private fun computeSmoothedPower(nowS: Double, windowS: Double): Int {
        val cutoff = nowS - windowS
        var sum = 0; var cnt = 0
        for ((ts, w) in powerTicks) {
            if (ts >= cutoff) { sum += w; cnt++ }
        }
        return if (cnt > 0) (sum.toDouble() / cnt).roundToInt() else powerWatts
    }

    private fun record1HzAnalytics(watts: Int) {
        val pw = max(0.0, watts.toDouble())
        pwr1HzSum += pw; pwr1HzCount++
        if (npWin30.size == 30) npWin30Sum -= npWin30.removeFirst()
        npWin30.addLast(pw); npWin30Sum += pw
        if (npWin30.size == 30) {
            npFourthSum += (npWin30Sum / 30.0).pow(4)
            npFourthCount++
        }
    }

    private fun pushChartPoint() {
        if (chartHistory.size >= 900) chartHistory.removeFirst()
        chartHistory.addLast(
            ChartPoint(
                t = sessionTimerS,
                hr = hrBpm,
                pwr = powerWatts,
                spd = speedKmh,
                inc = if (activityMode == ActivityMode.WALK) walkTargetInclinePct else gradePct,
                split = rowSplit500mS,
                spm = if (activityMode == ActivityMode.ROW) rowSpm else walkCadenceSpm,
            )
        )
    }

    private fun closeLap(trigger: Int) {
        val nowS = System.currentTimeMillis() / 1000.0
        if (lapStartIdx >= cyclingSamples.size) return
        val slice = cyclingSamples.subList(lapStartIdx, cyclingSamples.size)
        val hrs = slice.mapNotNull { it.heartRateBpm }
        val cads = slice.mapNotNull { it.cadenceRpm }.filter { it > 0 }
        val pwrs = slice.mapNotNull { it.powerWatts }
        val spds = slice.map { it.speedKmh / 3.6 }
        val lTimer = max(1.0, sessionTimerS - lapStartTimerS)
        val lDist = max(0.0, sessionDistanceM - lapStartDistM)
        laps.add(
            CyclingLapSummary(
                startUnixTs = lapStartTs, endUnixTs = nowS, elapsedS = max(1.0, nowS - lapStartTs),
                timerS = lTimer, distanceM = lDist,
                caloriesKcal = max(0, (sessionCaloriesKcal - lapStartKcal).roundToInt()),
                ascentM = max(0.0, sessionAscentM - lapStartAsc),
                descentM = max(0.0, sessionDescentM - lapStartDesc),
                startLatDeg = slice.first().latitudeDeg, startLonDeg = slice.first().longitudeDeg,
                endLatDeg = slice.last().latitudeDeg, endLonDeg = slice.last().longitudeDeg,
                avgSpeedMps = lDist / lTimer, maxSpeedMps = spds.maxOrNull() ?: 0.0,
                avgHr = if (hrs.isNotEmpty()) hrs.average().roundToInt() else null, maxHr = hrs.maxOrNull(),
                avgCadence = if (cads.isNotEmpty()) cads.average().roundToInt() else null, maxCadence = cads.maxOrNull(),
                avgPower = if (pwrs.isNotEmpty()) pwrs.average().roundToInt() else null, maxPower = pwrs.maxOrNull(),
                normalizedPower = Physiology.computeNormalizedPower(pwrs),
                totalWorkJoules = max(0, (sessionWorkJ - lapStartWorkJ).roundToInt()),
                lapTrigger = trigger,
            )
        )
        lapStartIdx = cyclingSamples.size; lapStartTs = nowS; lapStartTimerS = sessionTimerS
        lapStartDistM = sessionDistanceM; lapStartKcal = sessionCaloriesKcal
        lapStartAsc = sessionAscentM; lapStartDesc = sessionDescentM; lapStartWorkJ = sessionWorkJ
    }

    private fun buildCyclingSummary(nowS: Double): Pair<CyclingSessionSummary, String> {
        val prof = garmin.deviceProfile
        val subSport = if (bikeSubmode == "workout") {
            FitConstants.SUB_SPORT_INDOOR_CYCLING
        } else if (settings.sportMode == "road") {
            FitConstants.SUB_SPORT_ROAD
        } else {
            FitConstants.SUB_SPORT_VIRTUAL_ACTIVITY
        }
        val name = if (bikeSubmode == "workout" && structuredWorkout != null) {
            structuredWorkout!!.name
        } else {
            route?.name?.takeIf { it.isNotBlank() } ?: if (subSport == FitConstants.SUB_SPORT_ROAD) "Road Ride" else "Virtual Ride"
        }
        val s = CyclingSessionSummary(
            startUnixTs = if (sessionStartTs > 0) sessionStartTs else nowS - max(1.0, sessionTimerS),
            endUnixTs = nowS,
            totalElapsedS = max(1.0, sessionElapsedS),
            totalTimerS = max(1.0, sessionTimerS),
            totalDistanceM = sessionDistanceM,
            totalCaloriesKcal = sessionCaloriesKcal.roundToInt(),
            totalAscentM = sessionAscentM,
            totalDescentM = sessionDescentM,
            totalWorkJoules = sessionWorkJ.roundToInt(),
            ftpWatts = settings.ftpWatts,
            activityName = name,
            sport = FitConstants.SPORT_CYCLING,
            subSport = subSport,
            garminProductId = prof.productId,
            garminSerialNumber = prof.serialNumber,
            garminSoftwareVersion = prof.softwareVersion,
            samples = cyclingSamples.toList(),
            laps = laps.toList(),
            pauseEvents = pauseEvents.toList(),
        )
        return s to name
    }

    private fun buildWalkOrRowSummary(nowS: Double): Pair<WalkSessionSummary, String> {
        val prof = garmin.deviceProfile
        val isRow = activityMode == ActivityMode.ROW
        val sport = if (isRow) FitConstants.SPORT_ROWING else if (walkSport == "running") FitConstants.SPORT_RUNNING else FitConstants.SPORT_WALKING
        val subSport = if (isRow) FitConstants.SUB_SPORT_INDOOR_ROWING else FitConstants.SUB_SPORT_VIRTUAL_ACTIVITY
        val name = if (isRow) {
            if (rowSubmode == "workout" && rowStructuredWorkout != null) rowStructuredWorkout!!.name else "Indoor Rowing"
        } else if (walkSport == "running") "Virtual Run" else "Virtual Walk"
        val steps = if (isRow) rowStrokesTotal.roundToInt() else walkStepsTotal.roundToInt()
        val s = WalkSessionSummary(
            startUnixTs = if (sessionStartTs > 0) sessionStartTs else nowS - max(1.0, sessionTimerS),
            endUnixTs = nowS,
            totalElapsedS = max(1.0, sessionElapsedS),
            totalTimerS = max(1.0, sessionTimerS),
            totalDistanceM = sessionDistanceM,
            totalCaloriesKcal = sessionCaloriesKcal.roundToInt(),
            totalAscentM = sessionAscentM,
            totalDescentM = sessionDescentM,
            totalSteps = steps,
            totalWorkJoules = sessionWorkJ.roundToInt(),
            activityName = name,
            sport = sport,
            subSport = subSport,
            garminProductId = prof.productId,
            garminSerialNumber = prof.serialNumber,
            garminSoftwareVersion = prof.softwareVersion,
            samples = walkSamples.toList(),
            laps = if (isRow && rowSubmode == "workout") walkLaps.toList() else emptyList(),
        )
        return s to name
    }

    private fun atomicWriteBytesFsync(target: File, data: ByteArray) {
        val tmp = File(target.parentFile, "${target.name}.tmp")
        FileOutputStream(tmp).use { fos ->
            fos.write(data)
            fos.flush()
            fos.fd.sync()
        }
        if (!tmp.renameTo(target)) {
            target.delete()
            tmp.renameTo(target)
        }
    }

    private fun serializeCheckpointState(nowS: Double, actName: String): ByteArray {
        val root = JSONObject()
            .put("version", 1)
            .put("saved_ts_s", nowS)
            .put("activity_mode", activityMode.key)
            .put("bike_submode", bikeSubmode)
            .put("workout_step_idx", workoutStepIdx)
            .put("workout_step_offset_s", workoutStepOffsetS)
            .put("workout_completed", workoutCompleted)
            .put("row_submode", rowSubmode)
            .put("row_wo_step_idx", rowWoStepIdx)
            .put("row_wo_step_offset_s", rowWoStepOffsetS)
            .put("row_wo_completed", rowWoCompleted)
            .apply {
                rowStructuredWorkout?.let { put("row_structured_workout", it.toJson()) }
            }
            .put("activity_name", actName)
            .put("session_start_ts", sessionStartTs)
            .put("session_elapsed_s", sessionElapsedS)
            .put("session_timer_s", sessionTimerS)
            .put("session_distance_m", sessionDistanceM)
            .put("route_dist_m", routeDistM)
            .put("route_reversed", routeReversed)
            .put("session_calories_kcal", sessionCaloriesKcal)
            .put("session_ascent_m", sessionAscentM)
            .put("session_descent_m", sessionDescentM)
            .put("session_work_j", sessionWorkJ)
            .put("last_record_sec", lastRecordSec)
            .put("walk_sport", walkSport)
            .put("walk_steps_total", walkStepsTotal)
            .put("row_strokes_total", rowStrokesTotal)
            .put("row_best_split_500m_s", rowBestSplit500mS ?: JSONObject.NULL)
            .put("manual_offset", manualOffset)
            .put("lap_start_idx", lapStartIdx)
            .put("lap_start_ts", lapStartTs)
            .put("lap_start_timer_s", lapStartTimerS)
            .put("lap_start_dist_m", lapStartDistM)
            .put("lap_start_kcal", lapStartKcal)
            .put("lap_start_asc", lapStartAsc)
            .put("lap_start_desc", lapStartDesc)
            .put("lap_start_work_j", lapStartWorkJ)
            .put("next_auto_lap_m", nextAutoLapM)

        val pausesArr = JSONArray()
        for ((ts, ev) in pauseEvents) pausesArr.put(JSONArray().put(ts).put(ev))
        root.put("pause_events", pausesArr)

        if (activityMode == ActivityMode.BIKE) {
            if (bikeSubmode == "workout") {
                structuredWorkout?.let { root.put("structured_workout", it.toJson()) }
            }
            route?.let { r ->
                val coordsArr = JSONArray()
                for (p in r.points) coordsArr.put(JSONArray().put(p.lat).put(p.lon).put(p.elevM))
                root.put("route", JSONObject().put("name", r.name).put("coords", coordsArr))
            }
            val sArr = JSONArray()
            for (s in cyclingSamples) {
                sArr.put(
                    JSONArray()
                        .put(s.unixTimestamp).put(s.elapsedS).put(s.speedKmh).put(s.distanceM)
                        .put(s.latitudeDeg ?: JSONObject.NULL).put(s.longitudeDeg ?: JSONObject.NULL).put(s.altitudeM).put(s.gradePct)
                        .put(s.heartRateBpm ?: JSONObject.NULL)
                        .put(s.cadenceRpm ?: JSONObject.NULL)
                        .put(s.powerWatts ?: JSONObject.NULL)
                        .put(s.resistanceLevel ?: JSONObject.NULL)
                        .put(s.caloriesKcal)
                )
            }
            root.put("cycling_samples", sArr)
            val lArr = JSONArray()
            for (l in laps) {
                lArr.put(
                    JSONArray()
                        .put(l.startUnixTs).put(l.endUnixTs).put(l.elapsedS).put(l.timerS)
                        .put(l.distanceM).put(l.caloriesKcal).put(l.ascentM).put(l.descentM)
                        .put(l.startLatDeg ?: JSONObject.NULL).put(l.startLonDeg ?: JSONObject.NULL)
                        .put(l.endLatDeg ?: JSONObject.NULL).put(l.endLonDeg ?: JSONObject.NULL)
                        .put(l.avgSpeedMps).put(l.maxSpeedMps)
                        .put(l.avgHr ?: JSONObject.NULL).put(l.maxHr ?: JSONObject.NULL)
                        .put(l.avgCadence ?: JSONObject.NULL).put(l.maxCadence ?: JSONObject.NULL)
                        .put(l.avgPower ?: JSONObject.NULL).put(l.maxPower ?: JSONObject.NULL)
                        .put(l.normalizedPower ?: JSONObject.NULL).put(l.totalWorkJoules).put(l.lapTrigger)
                )
            }
            root.put("laps", lArr)
        } else {
            val sArr = JSONArray()
            for (s in walkSamples) {
                sArr.put(
                    JSONArray()
                        .put(s.unixTimestamp).put(s.elapsedS).put(s.speedKmh).put(s.distanceM)
                        .put(s.inclinePct).put(s.altitudeM)
                        .put(s.heartRateBpm ?: JSONObject.NULL)
                        .put(s.cadenceSpm ?: JSONObject.NULL)
                        .put(s.powerWatts ?: JSONObject.NULL)
                        .put(s.resistanceLevel ?: JSONObject.NULL)
                        .put(s.caloriesKcal).put(s.stepsTotal)
                )
            }
            root.put("walk_samples", sArr)
        }
        return root.toString().toByteArray(Charsets.UTF_8)
    }

    private fun maybeCheckpoint(nowS: Double) {
        val activeLen = if (activityMode == ActivityMode.BIKE) cyclingSamples.size else walkSamples.size
        if ((nowS - lastCheckpointTs) < 30.0 || activeLen < 5) return
        lastCheckpointTs = nowS
        val fitBytes: ByteArray
        val actName: String
        if (activityMode == ActivityMode.BIKE) {
            val (s, nm) = buildCyclingSummary(nowS)
            fitBytes = FitEncoder.encodeCyclingFitBytes(s)
            actName = nm
        } else {
            val (s, nm) = buildWalkOrRowSummary(nowS)
            fitBytes = FitEncoder.encodeWalkFitBytes(s)
            actName = nm
        }
        val stateBytes = serializeCheckpointState(nowS, actName)
        scope.launch(Dispatchers.IO) {
            runCatching { atomicWriteBytesFsync(checkpointFile, fitBytes) }
            runCatching { atomicWriteBytesFsync(checkpointStateFile, stateBytes) }
        }
    }

    private fun clearCheckpoint() {
        runCatching { if (checkpointFile.isFile) checkpointFile.delete() }
        runCatching { if (checkpointStateFile.isFile) checkpointStateFile.delete() }
        runCatching { File(activitiesDir, "${checkpointFile.name}.tmp").delete() }
        runCatching { File(activitiesDir, "${checkpointStateFile.name}.tmp").delete() }
    }

    private fun recoverPreviousCheckpoint() {
        if (checkpointStateFile.isFile && checkpointStateFile.length() > 32) {
            val parsed = runCatching {
                val j = JSONObject(checkpointStateFile.readText())
                val mode = ActivityMode.fromKey(j.optString("activity_mode", "bike"))
                val timerS = j.optDouble("session_timer_s", 0.0)
                val distM = j.optDouble("session_distance_m", 0.0)
                val kcal = j.optDouble("session_calories_kcal", 0.0).roundToInt()
                val savedMs = (j.optDouble("saved_ts_s", checkpointStateFile.lastModified() / 1000.0) * 1000.0).toLong()
                val nm = j.optString("activity_name", mode.label).ifBlank { mode.label }
                val hasSamples = (j.optJSONArray("cycling_samples")?.length() ?: 0) >= 5 ||
                    (j.optJSONArray("walk_samples")?.length() ?: 0) >= 5
                if (hasSamples && timerS >= 3.0) {
                    PendingRecoveryInfo(mode, nm, timerS, distM, kcal, savedMs, canResume = true)
                } else null
            }.getOrNull()
            if (parsed != null) {
                pendingRecovery = parsed
                lastEvent = "Interrupted workout found (${parsed.activityName}) — resume or save"
                return
            }
        }
        if (checkpointFile.isFile && checkpointFile.length() > 64) {
            runCatching {
                val meta = FitEncoder.readFitSummary(checkpointFile.readBytes())
                val mode = ActivityMode.fromKey(meta.mode)
                pendingRecovery = PendingRecoveryInfo(
                    activityMode = mode,
                    activityName = meta.activityName.ifBlank { mode.label },
                    timerS = meta.timerS,
                    distanceM = meta.distanceM,
                    caloriesKcal = meta.caloriesKcal,
                    savedTimestampMs = checkpointFile.lastModified(),
                    canResume = false,
                )
                lastEvent = "Interrupted workout found (${meta.activityName}) — save to History"
            }
        }
    }

    fun resumeRecoveredWorkout(): String? {
        if (!checkpointStateFile.isFile) return "No resumable checkpoint available"
        val err = synchronized(stateLock) {
            try {
                val j = JSONObject(checkpointStateFile.readText())
                val mode = ActivityMode.fromKey(j.optString("activity_mode", "bike"))
                activityMode = mode
                sessionStartTs = j.optDouble("session_start_ts", System.currentTimeMillis() / 1000.0)
                sessionTimerS = j.optDouble("session_timer_s", 0.0)
                sessionElapsedS = max(sessionTimerS, (System.currentTimeMillis() / 1000.0) - sessionStartTs)
                sessionDistanceM = j.optDouble("session_distance_m", 0.0)
                routeDistM = j.optDouble("route_dist_m", 0.0)
                routeReversed = j.optBoolean("route_reversed", false)
                sessionCaloriesKcal = j.optDouble("session_calories_kcal", 0.0)
                sessionAscentM = j.optDouble("session_ascent_m", 0.0)
                sessionDescentM = j.optDouble("session_descent_m", 0.0)
                sessionWorkJ = j.optDouble("session_work_j", 0.0)
                lastRecordSec = j.optInt("last_record_sec", sessionTimerS.toInt())
                walkSport = j.optString("walk_sport", "walking")
                walkStepsTotal = j.optDouble("walk_steps_total", 0.0)
                rowStrokesTotal = j.optDouble("row_strokes_total", 0.0)
                rowBestSplit500mS = if (j.isNull("row_best_split_500m_s")) null else j.optDouble("row_best_split_500m_s")
                manualOffset = j.optInt("manual_offset", 0)
                lapStartIdx = j.optInt("lap_start_idx", 0)
                lapStartTs = j.optDouble("lap_start_ts", sessionStartTs)
                lapStartTimerS = j.optDouble("lap_start_timer_s", 0.0)
                lapStartDistM = j.optDouble("lap_start_dist_m", 0.0)
                lapStartKcal = j.optDouble("lap_start_kcal", 0.0)
                lapStartAsc = j.optDouble("lap_start_asc", 0.0)
                lapStartDesc = j.optDouble("lap_start_desc", 0.0)
                lapStartWorkJ = j.optDouble("lap_start_work_j", 0.0)
                nextAutoLapM = j.optDouble("next_auto_lap_m", 1e12)

                pauseEvents.clear()
                j.optJSONArray("pause_events")?.let { arr ->
                    for (i in 0 until arr.length()) {
                        val row = arr.getJSONArray(i)
                        pauseEvents.add(row.getDouble(0) to row.getInt(1))
                    }
                }
                // Record a timer-stop pause event at the crash point so elapsed vs active time is exact
                val savedTs = j.optDouble("saved_ts_s", System.currentTimeMillis() / 1000.0)
                pauseEvents.add(savedTs to 4)

                cyclingSamples.clear()
                walkSamples.clear()
                laps.clear()
                resetLiveAnalytics()

                if (mode == ActivityMode.BIKE) {
                    bikeSubmode = j.optString("bike_submode", "route")
                    workoutStepIdx = j.optInt("workout_step_idx", 0)
                    workoutStepOffsetS = j.optDouble("workout_step_offset_s", 0.0)
                    workoutCompleted = j.optBoolean("workout_completed", false)
                    j.optJSONObject("structured_workout")?.let { woJson ->
                        structuredWorkout = StructuredWorkout.fromJson(woJson)
                    }
                } else if (mode == ActivityMode.ROW) {
                    rowSubmode = j.optString("row_submode", "free")
                    rowWoStepIdx = j.optInt("row_wo_step_idx", 0)
                    rowWoStepOffsetS = j.optDouble("row_wo_step_offset_s", 0.0)
                    rowWoCompleted = j.optBoolean("row_wo_completed", false)
                    j.optJSONObject("row_structured_workout")?.let { woJson ->
                        rowStructuredWorkout = StructuredWorkout.fromJson(woJson)
                    }
                }
                if (mode == ActivityMode.BIKE) {
                    j.optJSONObject("route")?.let { rObj ->
                        val coordsArr = rObj.optJSONArray("coords")
                        if (coordsArr != null && coordsArr.length() >= 2) {
                            val coords = ArrayList<Triple<Double, Double, Double>>(coordsArr.length())
                            for (i in 0 until coordsArr.length()) {
                                val c = coordsArr.getJSONArray(i)
                                coords.add(Triple(c.getDouble(0), c.getDouble(1), c.getDouble(2)))
                            }
                            val restored = RouteGeometry.buildRouteModel(coords, rObj.optString("name", "Recovered Route"))
                            route = restored
                            val samp = restored.sampleAtDistance(routeDistM)
                            lat = samp.lat; lon = samp.lon; elevM = samp.elevM
                            bearingDeg = if (routeReversed) (samp.bearingDeg + 180.0) % 360.0 else samp.bearingDeg
                            gradePct = if (routeReversed) -samp.gradePct else samp.gradePct
                            lastElevM = elevM
                        }
                    }
                    j.optJSONArray("cycling_samples")?.let { arr ->
                        for (i in 0 until arr.length()) {
                            val r = arr.getJSONArray(i)
                            val pwr = if (r.isNull(10)) null else r.getInt(10)
                            cyclingSamples.add(
                                CyclingRecordSample(
                                    unixTimestamp = r.getDouble(0), elapsedS = r.getDouble(1),
                                    speedKmh = r.getDouble(2), distanceM = r.getDouble(3),
                                    latitudeDeg = if (r.isNull(4)) null else r.getDouble(4),
                                    longitudeDeg = if (r.isNull(5)) null else r.getDouble(5),
                                    altitudeM = r.getDouble(6), gradePct = r.getDouble(7),
                                    heartRateBpm = if (r.isNull(8)) null else r.getInt(8),
                                    cadenceRpm = if (r.isNull(9)) null else r.getInt(9),
                                    powerWatts = pwr,
                                    resistanceLevel = if (r.isNull(11)) null else r.getInt(11),
                                    caloriesKcal = r.getInt(12),
                                )
                            )
                            record1HzAnalytics(pwr ?: 0)
                        }
                    }
                    j.optJSONArray("laps")?.let { arr ->
                        for (i in 0 until arr.length()) {
                            val r = arr.getJSONArray(i)
                            laps.add(
                                CyclingLapSummary(
                                    startUnixTs = r.getDouble(0), endUnixTs = r.getDouble(1),
                                    elapsedS = r.getDouble(2), timerS = r.getDouble(3),
                                    distanceM = r.getDouble(4), caloriesKcal = r.getInt(5),
                                    ascentM = r.getDouble(6), descentM = r.getDouble(7),
                                    startLatDeg = if (r.isNull(8)) null else r.getDouble(8),
                                    startLonDeg = if (r.isNull(9)) null else r.getDouble(9),
                                    endLatDeg = if (r.isNull(10)) null else r.getDouble(10),
                                    endLonDeg = if (r.isNull(11)) null else r.getDouble(11),
                                    avgSpeedMps = r.getDouble(12), maxSpeedMps = r.getDouble(13),
                                    avgHr = if (r.isNull(14)) null else r.getInt(14),
                                    maxHr = if (r.isNull(15)) null else r.getInt(15),
                                    avgCadence = if (r.isNull(16)) null else r.getInt(16),
                                    maxCadence = if (r.isNull(17)) null else r.getInt(17),
                                    avgPower = if (r.isNull(18)) null else r.getInt(18),
                                    maxPower = if (r.isNull(19)) null else r.getInt(19),
                                    normalizedPower = if (r.isNull(20)) null else r.getInt(20),
                                    totalWorkJoules = r.getInt(21), lapTrigger = r.getInt(22),
                                )
                            )
                        }
                    }
                } else {
                    j.optJSONArray("walk_samples")?.let { arr ->
                        val startIdx = max(0, arr.length() - 900)
                        for (i in 0 until arr.length()) {
                            val r = arr.getJSONArray(i)
                            val pwr = if (r.isNull(8)) null else r.getInt(8)
                            val hr = if (r.isNull(6)) null else r.getInt(6)
                            val cad = if (r.isNull(7)) null else r.getInt(7)
                            val spd = r.getDouble(2)
                            val inc = r.getDouble(4)
                            walkSamples.add(
                                WalkRecordSample(
                                    unixTimestamp = r.getDouble(0), elapsedS = r.getDouble(1),
                                    speedKmh = spd, distanceM = r.getDouble(3),
                                    inclinePct = inc, altitudeM = r.getDouble(5),
                                    heartRateBpm = hr, cadenceSpm = cad, powerWatts = pwr,
                                    resistanceLevel = if (r.isNull(9)) null else r.getInt(9),
                                    caloriesKcal = r.getInt(10), stepsTotal = r.getInt(11),
                                )
                            )
                            record1HzAnalytics(pwr ?: 0)
                            if (i >= startIdx) {
                                val spl = if (mode == ActivityMode.ROW && spd > 0.4) 500.0 / (spd / 3.6) else null
                                chartHistory.addLast(ChartPoint(r.getDouble(1), hr, pwr ?: 0, spd, inc, spl, cad ?: 0))
                            }
                        }
                    }
                }
                walkDistTracker.reset(ble.walkTel.nativeDistanceM)
                walkStepsTracker.reset(ble.walkTel.nativeSteps)
                rowDistTracker.reset(ble.rowTel.nativeDistanceM)
                rowStrokesTracker.reset(ble.rowTel.nativeStrokes)

                rideState = RideState.PAUSED
                autoPaused = true
                inactiveSinceTs = null
                activeSinceTs = null
                lastCheckpointTs = System.currentTimeMillis() / 1000.0
                pendingRecovery = null
                lastEvent = "Resumed workout (paused) — pedal or tap Resume to continue!"
                null
            } catch (e: Exception) {
                "Could not resume checkpoint: ${e.message}"
            }
        }
        if (err == null) {
            onRideStateChanged?.invoke(RideState.PAUSED)
            emitSnapshot()
        }
        return err
    }

    fun finalizeRecoveredWorkoutToHistory(): String {
        val msg = synchronized(stateLock) {
            if (checkpointFile.isFile && checkpointFile.length() > 64) {
                val dt = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date(checkpointFile.lastModified()))
                val recovered = File(activitiesDir, "recovered_workout_$dt.fit")
                val moved = checkpointFile.renameTo(recovered)
                clearCheckpoint()
                pendingRecovery = null
                if (moved) {
                    val meta = getCachedFitSummary(recovered)
                    recordSyncEntry(recovered.name, false, meta.activityName, meta.startUnixTs, null, "Recovered after unexpected exit")
                    cachedActivities = computeLocalActivities()
                    riderProfile = computeRiderPowerProfile()
                    lastEvent = "Saved recovered workout to History: ${recovered.name}"
                    "Saved ${recovered.name} to History (ready to upload)"
                } else {
                    "Could not move checkpoint file"
                }
            } else {
                clearCheckpoint()
                pendingRecovery = null
                "No checkpoint file found"
            }
        }
        emitSnapshot()
        return msg
    }

    fun discardRecoveredWorkout() {
        synchronized(stateLock) {
            clearCheckpoint()
            pendingRecovery = null
            lastEvent = "Discarded interrupted workout"
        }
        emitSnapshot()
    }

    private fun loadSyncManifest() {
        if (!manifestFile.isFile) return
        runCatching {
            val root = JSONObject(manifestFile.readText())
            for (k in root.keys()) {
                root.optJSONObject(k)?.let { syncManifest[k] = it }
            }
        }
    }

    private fun recordSyncEntry(
        filename: String,
        synced: Boolean,
        activityName: String = "",
        startUnixTs: Double? = null,
        activityId: String? = null,
        lastError: String = "",
    ) {
        synchronized(stateLock) {
            val prev = syncManifest[filename]
            val entry = JSONObject()
                .put("synced", synced)
                .put("activity_name", activityName.ifBlank { prev?.optString("activity_name", "") ?: "" })
                .put("activity_id", activityId ?: prev?.optString("activity_id", "") ?: "")
                .put("last_error", if (synced) "" else lastError)
            val ts = startUnixTs ?: prev?.optDouble("start_unix_ts", Double.NaN)?.takeIf { !it.isNaN() }
            if (ts != null) entry.put("start_unix_ts", ts)
            syncManifest[filename] = entry
            runCatching {
                val root = JSONObject()
                for ((k, v) in syncManifest) root.put(k, v)
                val tmp = File(activitiesDir, ".sync_manifest.json.tmp")
                tmp.writeText(root.toString(2))
                tmp.renameTo(manifestFile)
            }
        }
    }

    private fun getCachedFitSummary(file: File): FitActivitySummary {
        val mtime = file.lastModified(); val sz = file.length()
        val cached = fitSummaryCache[file.name]
        if (cached != null && cached.first == mtime && cached.second == sz) return cached.third
        val parsed = FitEncoder.readFitSummary(file.readBytes())
        fitSummaryCache[file.name] = Triple(mtime, sz, parsed)
        return parsed
    }

    private fun computeLocalActivities(): List<LocalActivityItem> {
        val manifestCopy = synchronized(stateLock) { syncManifest.toMap() }
        val files = activitiesDir.listFiles { f -> f.isFile && !f.name.startsWith(".") && f.name.endsWith(".fit", ignoreCase = true) }
            ?: return emptyList()
        return files.filter { it.length() >= 32 }.map { f ->
            val meta = getCachedFitSummary(f)
            val sInfo = manifestCopy[f.name]
            val syncState = when {
                sInfo == null -> "untracked"
                sInfo.optBoolean("synced", false) -> "synced"
                else -> "unsynced"
            }
            val startTs = sInfo?.optDouble("start_unix_ts", Double.NaN)?.takeIf { !it.isNaN() }
                ?: meta.startUnixTs ?: (f.lastModified() / 1000.0)
            val name = sInfo?.optString("activity_name")?.takeIf { it.isNotBlank() }
                ?: meta.activityName
            LocalActivityItem(
                filename = f.name,
                file = f,
                sizeKb = f.length() / 1024.0,
                startUnixTs = startTs,
                mode = meta.mode,
                sportLabel = meta.sportLabel,
                activityName = name,
                distanceM = meta.distanceM,
                timerS = meta.timerS,
                caloriesKcal = meta.caloriesKcal,
                avgHr = meta.avgHr,
                avgPower = meta.avgPower,
                ascentM = meta.ascentM,
                synced = syncState == "synced",
                syncState = syncState,
                lastError = sInfo?.optString("last_error", "") ?: "",
            )
        }.sortedByDescending { it.startUnixTs }
    }

    private fun computeRiderPowerProfile(): RiderPowerProfile {
        val ftp = settings.ftpWatts
        val fallback = RiderPowerProfile((ftp * 0.85).roundToInt(), (ftp * 0.85).roundToInt(), 0.025, 0.28, 0, "ftp")
        val bikeActs = cachedActivities.filter { it.mode == "bike" && it.timerS >= 600.0 && it.distanceM >= 5000.0 && (it.avgPower ?: 0) >= 50 }
        val chosen = bikeActs.take(6)
        if (chosen.isEmpty()) return fallback
        var flatSum = 0.0; var flatN = 0; var climbSum = 0.0; var climbN = 0; var climbGSum = 0.0; var allSum = 0.0; var allN = 0
        for (a in chosen) {
            val b = runCatching { FitEncoder.readFitPowerGradeBins(a.file.readBytes()) }.getOrNull() ?: continue
            flatSum += b.flatSum; flatN += b.flatN
            climbSum += b.climbSum; climbN += b.climbN; climbGSum += b.climbGradeSum
            allSum += b.allSum; allN += b.allN
        }
        if (allN < 60) {
            val avg = chosen.mapNotNull { it.avgPower }.average().roundToInt()
            return RiderPowerProfile(avg, avg, 0.025, 0.28, chosen.size, "history")
        }
        val avgP = allSum / allN
        val flatP = if (flatN >= 120) flatSum / flatN else avgP
        var boost = 0.025
        if (climbN >= 120 && flatP > 30.0) {
            val climbP = climbSum / climbN
            val avgG = climbGSum / climbN
            val ratioGain = max(0.0, (climbP / flatP) - 1.0)
            boost = (ratioGain / max(2.0, avgG - 1.5)).coerceIn(0.0, 0.05)
        }
        return RiderPowerProfile(flatP.roundToInt(), avgP.roundToInt(), boost, 0.28, chosen.size, "history")
    }

    private fun emitSnapshot() {
        val nowS = System.currentTimeMillis() / 1000.0
        val (eqDevs, hrDevs) = ble.listDevices()
        val snap = synchronized(stateLock) {
            val pwr3s = computeSmoothedPower(nowS, 3.0)
            val pwr10s = computeSmoothedPower(nowS, 10.0)
            val avgPwr = if (pwr1HzCount > 0) (pwr1HzSum / pwr1HzCount).roundToInt() else 0
            val npW: Int? = when {
                npFourthCount > 0 && (npFourthSum / npFourthCount) > 0 -> max(1, (npFourthSum / npFourthCount).pow(0.25).roundToInt())
                avgPwr > 0 -> avgPwr
                else -> null
            }
            val ifVal = if (npW != null && settings.ftpWatts > 0 && sessionTimerS >= 1.0) npW / settings.ftpWatts.toDouble() else null
            val tssVal = if (npW != null && ifVal != null && settings.ftpWatts > 0) (sessionTimerS * npW * ifVal) / (settings.ftpWatts * 36.0) else null
            val avgRowSplit = if (activityMode == ActivityMode.ROW && sessionDistanceM > 5.0 && sessionTimerS > 1.0) {
                val spd = sessionDistanceM / sessionTimerS
                if (spd > 0.1) 500.0 / spd else null
            } else null
            val distPerStroke = if (rowStrokesTotal >= 1.0) sessionDistanceM / rowStrokesTotal else 0.0
            val prof = garmin.deviceProfile
            val unsynced = cachedActivities.count { it.syncState == "unsynced" }

            val activeWoState: ActiveWorkoutState? = if (bikeSubmode == "workout" && structuredWorkout != null) {
                val wo = structuredWorkout!!
                val woT = sessionTimerS + workoutStepOffsetS
                val pos = wo.stepAt(woT)
                val nxt = wo.steps.getOrNull(pos.index + 1)
                ActiveWorkoutState(
                    name = wo.name,
                    intensity = wo.intensity,
                    durationS = wo.durationS,
                    elapsedS = min(wo.durationS.toDouble(), woT),
                    remainingS = max(0.0, wo.durationS - woT),
                    completed = workoutCompleted,
                    targetKcal = wo.targetKcal,
                    estKcal = wo.estKcal,
                    stepIdx = pos.index,
                    stepCount = wo.steps.size,
                    stepName = pos.step.name,
                    stepKind = pos.step.kind,
                    stepDurationS = pos.step.durationS,
                    stepElapsedS = pos.stepElapsedS,
                    stepRemainingS = pos.stepRemainingS,
                    targetWatts = pos.step.targetWatts,
                    targetPctFtp = pos.step.targetPctFtp,
                    targetCadenceRpm = pos.step.targetCadenceRpm,
                    targetLevel = (pos.step.targetLevel + manualOffset).coerceIn(settings.minLevel, settings.maxLevel),
                    nextName = nxt?.name ?: "Finish",
                    nextWatts = nxt?.targetWatts ?: 0,
                    nextDurationS = nxt?.durationS ?: 0,
                )
            } else null

            val activeRowWoState: ActiveWorkoutState? = if (rowSubmode == "workout" && rowStructuredWorkout != null) {
                val rwo = rowStructuredWorkout!!
                val rwoT = sessionTimerS + rowWoStepOffsetS
                val rpos = rwo.stepAt(rwoT)
                val rnxt = rwo.steps.getOrNull(rpos.index + 1)
                ActiveWorkoutState(
                    name = rwo.name,
                    intensity = rwo.intensity,
                    durationS = rwo.durationS,
                    elapsedS = min(rwo.durationS.toDouble(), rwoT),
                    remainingS = max(0.0, rwo.durationS - rwoT),
                    completed = rowWoCompleted,
                    targetKcal = rwo.targetKcal,
                    estKcal = rwo.estKcal,
                    stepIdx = rpos.index,
                    stepCount = rwo.steps.size,
                    stepName = rpos.step.name,
                    stepKind = rpos.step.kind,
                    stepDurationS = rpos.step.durationS,
                    stepElapsedS = rpos.stepElapsedS,
                    stepRemainingS = rpos.stepRemainingS,
                    targetWatts = rpos.step.targetWatts,
                    targetPctFtp = rpos.step.targetPctFtp,
                    targetCadenceRpm = rpos.step.targetCadenceRpm,
                    targetLevel = (rpos.step.targetLevel + rowManualOffset).coerceIn(1, rowMaxLevel),
                    nextName = rnxt?.name ?: "Finish",
                    nextWatts = rnxt?.targetWatts ?: 0,
                    nextDurationS = rnxt?.durationS ?: 0,
                    targetSplit500mS = rpos.step.targetSplit500mS ?: StructuredWorkoutGenerator.rowWattsToSplit500m(rpos.step.targetWatts.toDouble()),
                )
            } else null

            WorkoutUiSnapshot(
                activityMode = activityMode,
                bikeSubmode = bikeSubmode,
                structuredWorkout = structuredWorkout,
                activeWorkoutState = activeWoState,
                rowSubmode = rowSubmode,
                rowStructuredWorkout = rowStructuredWorkout,
                activeRowWorkoutState = activeRowWoState,
                rowManualOffset = rowManualOffset,
                rowTargetLevel = rowTargetLevel,
                rideState = rideState,
                autoPaused = autoPaused,
                settings = settings,
                route = route,
                savedRoutes = cachedSavedRoutes,
                riderProfile = riderProfile,
                lat = lat, lon = lon, elevM = elevM, bearingDeg = bearingDeg,
                gradePct = gradePct, effectiveGradePct = effectiveGradePct,
                routeDistM = routeDistM, routeReversed = routeReversed,
                speedKmh = speedKmh, powerWatts = powerWatts, power3sW = pwr3s, power10sW = pwr10s,
                avgPowerW = avgPwr, npWatts = npW, intensityFactor = ifVal, tss = tssVal,
                wPerKg = if (pwr3s > 0) pwr3s / max(30.0, settings.weightKg) else 0.0,
                cadenceRpm = cadenceRpm, hrBpm = hrBpm, hrBatteryPct = hrBatteryPct,
                targetLevel = targetLevel, bikeLevel = ble.bikeTel.resistanceLevel ?: targetLevel,
                manualOffset = manualOffset, timerS = sessionTimerS, elapsedS = sessionElapsedS,
                distanceM = sessionDistanceM, ascentM = sessionAscentM, descentM = sessionDescentM,
                caloriesKcal = sessionCaloriesKcal.roundToInt(), workKj = sessionWorkJ / 1000.0,
                laps = laps.size,
                walkSport = walkSport, walkTargetSpeedKmh = walkTargetSpeedKmh,
                walkTargetInclinePct = walkTargetInclinePct, walkSteps = walkStepsTotal.roundToInt(),
                walkCadenceSpm = walkCadenceSpm,
                nativeWalkDistActive = walkDistTracker.active, nativeWalkStepsActive = walkStepsTracker.active,
                rowLevel = ble.rowTel.nativeLevel,
                rowMaxLevel = rowMaxLevel, rowSpm = rowSpm, rowStrokes = rowStrokesTotal.roundToInt(),
                rowSplit500mS = rowSplit500mS, rowAvgSplit500mS = avgRowSplit,
                rowBestSplit500mS = rowBestSplit500mS, rowDistPerStrokeM = distPerStroke,
                nativeRowDistActive = rowDistTracker.active, nativeRowStrokesActive = rowStrokesTracker.active,
                equipmentConnected = ble.equipmentConnected.value,
                equipmentName = ble.equipmentName.value,
                equipmentStatus = ble.equipmentStatus.value,
                hrConnected = ble.hrConnected.value,
                hrName = ble.hrName.value,
                hrStatus = ble.hrStatus.value,
                discoveredEquipment = eqDevs, discoveredHrs = hrDevs,
                garminAuthenticated = garmin.isAuthenticated, garminEmail = garmin.userEmail,
                garminDeviceName = prof.displayName, garminProductId = prof.productId,
                garminSwVersion = "${prof.softwareVersion / 100}.${"%02d".format(prof.softwareVersion % 100)}",
                activities = cachedActivities, unsyncedCount = unsynced,
                chartHistory = chartHistory.toList(),
                lastEvent = lastEvent,
                postRideSummary = postRideSummary,
                pendingRecovery = pendingRecovery,
            )
        }
        _uiState.value = snap
    }
}

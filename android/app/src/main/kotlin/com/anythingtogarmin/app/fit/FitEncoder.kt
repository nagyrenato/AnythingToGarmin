package com.anythingtogarmin.app.fit

import com.anythingtogarmin.app.domain.Physiology
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.charset.StandardCharsets
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.roundToLong

object FitConstants {
    const val FIT_EPOCH_OFFSET = 631065600L

    // Base types
    const val FIT_ENUM = 0x00
    const val FIT_SINT8 = 0x01
    const val FIT_UINT8 = 0x02
    const val FIT_SINT16 = 0x83
    const val FIT_UINT16 = 0x84
    const val FIT_SINT32 = 0x85
    const val FIT_UINT32 = 0x86
    const val FIT_STRING = 0x07
    const val FIT_UINT32Z = 0x8C

    // Invalid sentinels
    const val UINT8_INVALID = 0xFF
    const val SINT16_INVALID = 0x7FFF
    const val UINT16_INVALID = 0xFFFF
    const val SINT32_INVALID = 0x7FFFFFFF
    const val UINT32_INVALID = -1 // 0xFFFFFFFF unsigned

    // Global message numbers
    const val MESG_FILE_ID = 0
    const val MESG_SPORT = 12
    const val MESG_SESSION = 18
    const val MESG_LAP = 19
    const val MESG_RECORD = 20
    const val MESG_EVENT = 21
    const val MESG_DEVICE_INFO = 23
    const val MESG_ACTIVITY = 34

    // Sport & SubSport
    const val SPORT_RUNNING = 1
    const val SPORT_CYCLING = 2
    const val SPORT_FITNESS_EQUIPMENT = 4
    const val SPORT_WALKING = 11
    const val SPORT_ROWING = 15

    const val SUB_SPORT_GENERIC = 0
    const val SUB_SPORT_TREADMILL = 1
    const val SUB_SPORT_INDOOR_CYCLING = 6
    const val SUB_SPORT_ROAD = 7
    const val SUB_SPORT_INDOOR_ROWING = 14
    const val SUB_SPORT_VIRTUAL_ACTIVITY = 58

    const val MANUFACTURER_GARMIN = 1
    const val GARMIN_PRODUCT_VENU_4 = 4643
    const val UPLOAD_DEVICE_SERIAL = 3443663310L
    const val GARMIN_SW_VERSION = 1832
}

data class WalkRecordSample(
    val unixTimestamp: Double,
    val elapsedS: Double,
    val speedKmh: Double,
    val distanceM: Double,
    val inclinePct: Double = 0.0,
    val altitudeM: Double = 100.0,
    val heartRateBpm: Int? = null,
    val cadenceSpm: Int? = null,
    val powerWatts: Int? = null,
    val resistanceLevel: Int? = null,
    val caloriesKcal: Int = 0,
    val stepsTotal: Int = 0,
)

data class WalkLapSummary(
    val startUnixTs: Double,
    val endUnixTs: Double,
    val elapsedS: Double,
    val timerS: Double,
    val distanceM: Double,
    val caloriesKcal: Int,
    val ascentM: Double = 0.0,
    val descentM: Double = 0.0,
    val totalStrides: Int = 0,
    val avgSpeedMps: Double = 0.0,
    val maxSpeedMps: Double = 0.0,
    val avgHr: Int? = null,
    val maxHr: Int? = null,
    val avgCadence: Int? = null,
    val maxCadence: Int? = null,
    val avgPower: Int? = null,
    val maxPower: Int? = null,
    val lapTrigger: Int = 7,
)

data class WalkSessionSummary(
    val startUnixTs: Double,
    val endUnixTs: Double,
    val totalElapsedS: Double,
    val totalTimerS: Double,
    val totalDistanceM: Double,
    val totalCaloriesKcal: Int,
    val totalAscentM: Double,
    val totalDescentM: Double,
    val totalSteps: Int,
    val totalWorkJoules: Int = 0,
    val activityName: String = "Virtual Walk",
    val sport: Int = FitConstants.SPORT_WALKING,
    val subSport: Int = FitConstants.SUB_SPORT_VIRTUAL_ACTIVITY,
    val garminProductId: Int = FitConstants.GARMIN_PRODUCT_VENU_4,
    val garminSerialNumber: Long = FitConstants.UPLOAD_DEVICE_SERIAL,
    val garminSoftwareVersion: Int = FitConstants.GARMIN_SW_VERSION,
    val samples: List<WalkRecordSample> = emptyList(),
    val laps: List<WalkLapSummary> = emptyList(),
)

data class CyclingRecordSample(
    val unixTimestamp: Double,
    val elapsedS: Double,
    val speedKmh: Double,
    val distanceM: Double,
    val latitudeDeg: Double? = null,
    val longitudeDeg: Double? = null,
    val altitudeM: Double = 0.0,
    val gradePct: Double = 0.0,
    val heartRateBpm: Int? = null,
    val cadenceRpm: Int? = null,
    val powerWatts: Int? = null,
    val resistanceLevel: Int? = null,
    val caloriesKcal: Int = 0,
)

data class CyclingLapSummary(
    val startUnixTs: Double,
    val endUnixTs: Double,
    val elapsedS: Double,
    val timerS: Double,
    val distanceM: Double,
    val caloriesKcal: Int = 0,
    val ascentM: Double = 0.0,
    val descentM: Double = 0.0,
    val startLatDeg: Double? = null,
    val startLonDeg: Double? = null,
    val endLatDeg: Double? = null,
    val endLonDeg: Double? = null,
    val avgSpeedMps: Double = 0.0,
    val maxSpeedMps: Double = 0.0,
    val avgHr: Int? = null,
    val maxHr: Int? = null,
    val avgCadence: Int? = null,
    val maxCadence: Int? = null,
    val avgPower: Int? = null,
    val maxPower: Int? = null,
    val normalizedPower: Int? = null,
    val totalWorkJoules: Int = 0,
    val lapTrigger: Int = 7,
)

data class CyclingSessionSummary(
    val startUnixTs: Double,
    val endUnixTs: Double,
    val totalElapsedS: Double,
    val totalTimerS: Double,
    val totalDistanceM: Double,
    val totalCaloriesKcal: Int,
    val totalAscentM: Double,
    val totalDescentM: Double,
    val totalWorkJoules: Int = 0,
    val ftpWatts: Int? = null,
    val activityName: String = "Virtual Ride",
    val sport: Int = FitConstants.SPORT_CYCLING,
    val subSport: Int = FitConstants.SUB_SPORT_VIRTUAL_ACTIVITY,
    val garminProductId: Int = FitConstants.GARMIN_PRODUCT_VENU_4,
    val garminSerialNumber: Long = FitConstants.UPLOAD_DEVICE_SERIAL,
    val garminSoftwareVersion: Int = FitConstants.GARMIN_SW_VERSION,
    val samples: List<CyclingRecordSample> = emptyList(),
    val laps: List<CyclingLapSummary> = emptyList(),
    val pauseEvents: List<Pair<Double, Int>> = emptyList(),
)

data class FitActivitySummary(
    val sport: Int? = null,
    val subSport: Int? = null,
    val mode: String = "other",
    val sportLabel: String = "Activity",
    val activityName: String = "Activity",
    val startUnixTs: Double? = null,
    val timerS: Double = 0.0,
    val elapsedS: Double = 0.0,
    val distanceM: Double = 0.0,
    val caloriesKcal: Int = 0,
    val avgHr: Int? = null,
    val maxHr: Int? = null,
    val avgPower: Int? = null,
    val npWatts: Int? = null,
    val ascentM: Double = 0.0,
)

data class FitPowerGradeBins(
    val flatSum: Double = 0.0,
    val flatN: Int = 0,
    val climbSum: Double = 0.0,
    val climbN: Int = 0,
    val climbGradeSum: Double = 0.0,
    val allSum: Double = 0.0,
    val allN: Int = 0,
)

object FitEncoder {
    private val CRC_TABLE = intArrayOf(
        0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400
    )

    fun fitCrc16(data: ByteArray, initialCrc: Int = 0): Int {
        var crc = initialCrc
        for (b in data) {
            val byteVal = b.toInt() and 0xFF
            var tmp = CRC_TABLE[crc and 0x0F]
            crc = (crc ushr 4) and 0x0FFF
            crc = crc xor tmp xor CRC_TABLE[byteVal and 0x0F]
            tmp = CRC_TABLE[crc and 0x0F]
            crc = (crc ushr 4) and 0x0FFF
            crc = crc xor tmp xor CRC_TABLE[(byteVal ushr 4) and 0x0F]
        }
        return crc and 0xFFFF
    }

    fun unixToFitTimestamp(unixTs: Double): Long =
        max(0L, unixTs.roundToLong() - FitConstants.FIT_EPOCH_OFFSET)

    fun degToSemicircles(deg: Double?): Int {
        if (deg == null) return FitConstants.SINT32_INVALID
        val v = (deg * (2147483648.0 / 180.0)).roundToLong()
        return v.coerceIn(-2147483647L, 2147483647L).toInt()
    }

    private fun altToFit(altM: Double?): Int {
        if (altM == null) return FitConstants.UINT16_INVALID
        return ((altM + 500.0) * 5.0).roundToInt().coerceIn(0, 65534)
    }

    private fun gradeToFit(gradePct: Double?): Int {
        if (gradePct == null) return FitConstants.SINT16_INVALID
        return (gradePct * 100.0).roundToInt().coerceIn(-32767, 32766)
    }

    private fun buildDef(localNum: Int, globalNum: Int, fields: List<Triple<Int, Int, Int>>): ByteArray {
        val bb = ByteBuffer.allocate(6 + fields.size * 3).order(ByteOrder.LITTLE_ENDIAN)
        bb.put((0x40 or (localNum and 0x0F)).toByte())
        bb.put(0)
        bb.put(0)
        bb.putShort(globalNum.toShort())
        bb.put(fields.size.toByte())
        for ((fNum, fSize, fType) in fields) {
            bb.put(fNum.toByte())
            bb.put(fSize.toByte())
            bb.put(fType.toByte())
        }
        return bb.array()
    }

    private fun buildData(localNum: Int, payload: ByteArray): ByteArray {
        val out = ByteArray(1 + payload.size)
        out[0] = (localNum and 0x0F).toByte()
        System.arraycopy(payload, 0, out, 1, payload.size)
        return out
    }

    private fun padName24(name: String): ByteArray {
        val raw = name.toByteArray(StandardCharsets.UTF_8)
        val out = ByteArray(24)
        val n = min(23, raw.size)
        System.arraycopy(raw, 0, out, 0, n)
        return out
    }

    private fun localOffsetSeconds(unixTs: Double): Long =
        TimeZone.getDefault().getOffset((unixTs * 1000.0).toLong()) / 1000L

    private fun wrapWithHeaderAndCrc(body: ByteArray): ByteArray {
        val hdrNoCrc = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN)
            .put(14.toByte())
            .put(0x20.toByte())
            .putShort(2116.toShort())
            .putInt(body.size)
            .put(".FIT".toByteArray(StandardCharsets.US_ASCII))
            .array()
        val hdrCrc = fitCrc16(hdrNoCrc)
        val fullNoCrc = ByteArray(14 + body.size)
        System.arraycopy(hdrNoCrc, 0, fullNoCrc, 0, 12)
        fullNoCrc[12] = (hdrCrc and 0xFF).toByte()
        fullNoCrc[13] = ((hdrCrc ushr 8) and 0xFF).toByte()
        System.arraycopy(body, 0, fullNoCrc, 14, body.size)
        val fileCrc = fitCrc16(fullNoCrc)
        val result = ByteArray(fullNoCrc.size + 2)
        System.arraycopy(fullNoCrc, 0, result, 0, fullNoCrc.size)
        result[fullNoCrc.size] = (fileCrc and 0xFF).toByte()
        result[fullNoCrc.size + 1] = ((fileCrc ushr 8) and 0xFF).toByte()
        return result
    }

    fun encodeWalkFitBytes(session: WalkSessionSummary): ByteArray {
        val body = ByteArrayOutputStream()
        val startFitTs = unixToFitTimestamp(session.startUnixTs)
        var endFitTs = max(startFitTs + 1L, unixToFitTimestamp(session.endUnixTs))

        // 1. file_id
        body.write(buildDef(0, FitConstants.MESG_FILE_ID, listOf(
            Triple(3, 4, FitConstants.FIT_UINT32Z),
            Triple(4, 4, FitConstants.FIT_UINT32),
            Triple(1, 2, FitConstants.FIT_UINT16),
            Triple(2, 2, FitConstants.FIT_UINT16),
            Triple(5, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_ENUM),
        )))
        body.write(buildData(0, ByteBuffer.allocate(15).order(ByteOrder.LITTLE_ENDIAN)
            .putInt((session.garminSerialNumber and 0xFFFFFFFFL).toInt())
            .putInt(startFitTs.toInt())
            .putShort(FitConstants.MANUFACTURER_GARMIN.toShort())
            .putShort(session.garminProductId.toShort())
            .putShort(0)
            .put(4)
            .array()))

        // 2. device_info
        body.write(buildDef(1, FitConstants.MESG_DEVICE_INFO, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(3, 4, FitConstants.FIT_UINT32Z),
            Triple(2, 2, FitConstants.FIT_UINT16),
            Triple(4, 2, FitConstants.FIT_UINT16),
            Triple(5, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_UINT8),
            Triple(25, 1, FitConstants.FIT_ENUM),
        )))
        body.write(buildData(1, ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(startFitTs.toInt())
            .putInt((session.garminSerialNumber and 0xFFFFFFFFL).toInt())
            .putShort(FitConstants.MANUFACTURER_GARMIN.toShort())
            .putShort(session.garminProductId.toShort())
            .putShort(session.garminSoftwareVersion.toShort())
            .put(0)
            .put(5)
            .array()))

        // 2b. sport
        val namePadded = padName24(session.activityName)
        body.write(buildDef(7, FitConstants.MESG_SPORT, listOf(
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(3, 24, FitConstants.FIT_STRING),
        )))
        body.write(buildData(7, ByteBuffer.allocate(26).order(ByteOrder.LITTLE_ENDIAN)
            .put(session.sport.toByte())
            .put(session.subSport.toByte())
            .put(namePadded)
            .array()))

        // 3. event — timer start
        body.write(buildDef(2, FitConstants.MESG_EVENT, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(4, 1, FitConstants.FIT_UINT8),
        )))
        body.write(buildData(2, ByteBuffer.allocate(7).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(startFitTs.toInt()).put(0).put(0).put(0).array()))

        // 4. record
        body.write(buildDef(3, FitConstants.MESG_RECORD, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(5, 4, FitConstants.FIT_UINT32),
            Triple(73, 4, FitConstants.FIT_UINT32),
            Triple(78, 4, FitConstants.FIT_UINT32),
            Triple(6, 2, FitConstants.FIT_UINT16),
            Triple(2, 2, FitConstants.FIT_UINT16),
            Triple(7, 2, FitConstants.FIT_UINT16),
            Triple(9, 2, FitConstants.FIT_SINT16),
            Triple(33, 2, FitConstants.FIT_UINT16),
            Triple(3, 1, FitConstants.FIT_UINT8),
            Triple(4, 1, FitConstants.FIT_UINT8),
            Triple(10, 1, FitConstants.FIT_UINT8),
        )))

        val samples = session.samples.ifEmpty {
            listOf(
                WalkRecordSample(session.startUnixTs, 0.0, 0.0, 0.0),
                WalkRecordSample(session.endUnixTs, max(1.0, session.totalTimerS), 0.0, session.totalDistanceM, caloriesKcal = session.totalCaloriesKcal)
            )
        }
        var maxSpeedMms = 0
        val hrValues = mutableListOf<Int>()
        val cadValues = mutableListOf<Int>()
        val pwrValues = mutableListOf<Int>()
        var lastFitTs = startFitTs - 1L

        for (s in samples) {
            val recTs = max(lastFitTs + 1L, unixToFitTimestamp(s.unixTimestamp))
            lastFitTs = recTs
            val distCm = max(0L, (s.distanceM * 100.0).roundToLong())
            val speedMms = (max(0.0, s.speedKmh / 3.6) * 1000.0).roundToInt().coerceIn(0, 65534)
            maxSpeedMms = max(maxSpeedMms, speedMms)
            val altScaled = altToFit(s.altitudeM)
            val gradeScaled = gradeToFit(s.inclinePct)
            val kcal = s.caloriesKcal.coerceIn(0, 65534)
            val hrByte = if (s.heartRateBpm != null && s.heartRateBpm in 25..250) {
                hrValues.add(s.heartRateBpm); s.heartRateBpm
            } else FitConstants.UINT8_INVALID
            val cadByte = if (s.cadenceSpm != null && s.cadenceSpm > 0) {
                val c = if (session.sport == FitConstants.SPORT_ROWING) {
                    s.cadenceSpm.coerceIn(1, 254)
                } else {
                    (s.cadenceSpm / 2.0).roundToInt().coerceIn(1, 254)
                }
                cadValues.add(c); c
            } else FitConstants.UINT8_INVALID
            val pwrVal = if (s.powerWatts != null && s.powerWatts >= 0) {
                val p = s.powerWatts.coerceIn(0, 65534); pwrValues.add(p); p
            } else FitConstants.UINT16_INVALID
            val resByte = if (s.resistanceLevel != null && s.resistanceLevel in 1..254) {
                s.resistanceLevel
            } else FitConstants.UINT8_INVALID

            body.write(buildData(3, ByteBuffer.allocate(29).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(recTs.toInt())
                .putInt(distCm.toInt())
                .putInt(speedMms)
                .putInt(altScaled)
                .putShort(speedMms.toShort())
                .putShort(altScaled.toShort())
                .putShort(pwrVal.toShort())
                .putShort(gradeScaled.toShort())
                .putShort(kcal.toShort())
                .put(hrByte.toByte())
                .put(cadByte.toByte())
                .put(resByte.toByte())
                .array()))
        }

        endFitTs = max(endFitTs, lastFitTs)
        val localEndFitTs = endFitTs + localOffsetSeconds(session.endUnixTs)

        // 5. event — timer stop
        body.write(buildData(2, ByteBuffer.allocate(7).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(endFitTs.toInt()).put(0).put(4).put(0).array()))

        val elapsedMs = max(1000L, (session.totalElapsedS * 1000.0).roundToLong())
        val timerMs = max(1000L, (session.totalTimerS * 1000.0).roundToLong())
        val totalDistCm = max(0L, (session.totalDistanceM * 100.0).roundToLong())
        val avgSpeedMps = if (session.totalTimerS > 0.0) session.totalDistanceM / session.totalTimerS else 0.0
        val avgSpeedMms = (avgSpeedMps * 1000.0).roundToInt().coerceIn(0, 65534)
        maxSpeedMms = max(avgSpeedMms, maxSpeedMms)

        val avgHr = if (hrValues.isNotEmpty()) hrValues.average().roundToInt() else FitConstants.UINT8_INVALID
        val maxHr = hrValues.maxOrNull() ?: FitConstants.UINT8_INVALID
        val avgCad = if (cadValues.isNotEmpty()) cadValues.average().roundToInt() else FitConstants.UINT8_INVALID
        val maxCad = cadValues.maxOrNull() ?: FitConstants.UINT8_INVALID
        val avgPwr = if (pwrValues.isNotEmpty()) pwrValues.average().roundToInt() else FitConstants.UINT16_INVALID
        val maxPwr = pwrValues.maxOrNull() ?: FitConstants.UINT16_INVALID
        val totalKcal = session.totalCaloriesKcal.coerceIn(0, 65534)
        val totalAsc = session.totalAscentM.roundToInt().coerceIn(0, 65534)
        val totalDesc = session.totalDescentM.roundToInt().coerceIn(0, 65534)

        var effSteps = session.totalSteps
        if (effSteps <= 0 && cadValues.isNotEmpty()) {
            effSteps = if (session.sport == FitConstants.SPORT_ROWING) {
                cadValues.sumOf { it / 60.0 }.roundToInt()
            } else {
                cadValues.sumOf { it * 2.0 / 60.0 }.roundToInt()
            }
        }
        val totalStrides: Int = if (effSteps > 0) {
            if (session.sport == FitConstants.SPORT_ROWING) max(1, effSteps)
            else max(1, (effSteps / 2.0).roundToInt())
        } else FitConstants.UINT32_INVALID

        val totalWorkJ: Int = when {
            session.totalWorkJoules > 0 -> session.totalWorkJoules
            pwrValues.isNotEmpty() -> pwrValues.sum()
            else -> FitConstants.UINT32_INVALID
        }

        // 6. lap
        body.write(buildDef(4, FitConstants.MESG_LAP, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(2, 4, FitConstants.FIT_UINT32),
            Triple(7, 4, FitConstants.FIT_UINT32),
            Triple(8, 4, FitConstants.FIT_UINT32),
            Triple(9, 4, FitConstants.FIT_UINT32),
            Triple(10, 4, FitConstants.FIT_UINT32),
            Triple(110, 4, FitConstants.FIT_UINT32),
            Triple(111, 4, FitConstants.FIT_UINT32),
            Triple(254, 2, FitConstants.FIT_UINT16),
            Triple(11, 2, FitConstants.FIT_UINT16),
            Triple(13, 2, FitConstants.FIT_UINT16),
            Triple(14, 2, FitConstants.FIT_UINT16),
            Triple(19, 2, FitConstants.FIT_UINT16),
            Triple(20, 2, FitConstants.FIT_UINT16),
            Triple(21, 2, FitConstants.FIT_UINT16),
            Triple(22, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(15, 1, FitConstants.FIT_UINT8),
            Triple(16, 1, FitConstants.FIT_UINT8),
            Triple(17, 1, FitConstants.FIT_UINT8),
            Triple(18, 1, FitConstants.FIT_UINT8),
            Triple(24, 1, FitConstants.FIT_ENUM),
            Triple(25, 1, FitConstants.FIT_ENUM),
            Triple(39, 1, FitConstants.FIT_ENUM),
        )))
        val lapsToWrite = session.laps.ifEmpty {
            listOf(
                WalkLapSummary(
                    startUnixTs = session.startUnixTs,
                    endUnixTs = session.endUnixTs,
                    elapsedS = session.totalElapsedS,
                    timerS = session.totalTimerS,
                    distanceM = session.totalDistanceM,
                    caloriesKcal = totalKcal,
                    ascentM = session.totalAscentM,
                    descentM = session.totalDescentM,
                    totalStrides = if (totalStrides == FitConstants.UINT32_INVALID.toInt()) 0 else totalStrides,
                    avgSpeedMps = avgSpeedMms / 1000.0,
                    maxSpeedMps = maxSpeedMms / 1000.0,
                    avgHr = if (avgHr != FitConstants.UINT8_INVALID) avgHr else null,
                    maxHr = if (maxHr != FitConstants.UINT8_INVALID) maxHr else null,
                    avgCadence = if (avgCad != FitConstants.UINT8_INVALID) avgCad else null,
                    maxCadence = if (maxCad != FitConstants.UINT8_INVALID) maxCad else null,
                    avgPower = if (avgPwr != FitConstants.UINT16_INVALID) avgPwr else null,
                    maxPower = if (maxPwr != FitConstants.UINT16_INVALID) maxPwr else null,
                    lapTrigger = 7,
                )
            )
        }
        lapsToWrite.forEachIndexed { lapIdx, lap ->
            val lStartTs = unixToFitTimestamp(lap.startUnixTs)
            val lEndTs = max(lStartTs + 1L, unixToFitTimestamp(lap.endUnixTs))
            val lElapsedMs = max(1000L, (lap.elapsedS * 1000.0).roundToLong())
            val lTimerMs = max(1000L, (lap.timerS * 1000.0).roundToLong())
            val lDistCm = max(0L, (lap.distanceM * 100.0).roundToLong())
            val lStrides = if (session.laps.isNotEmpty() || totalStrides != FitConstants.UINT32_INVALID.toInt()) lap.totalStrides else FitConstants.UINT32_INVALID.toInt()
            val lAvgSpd = (lap.avgSpeedMps * 1000.0).roundToInt().coerceIn(0, 65534)
            val lMaxSpd = max(lAvgSpd, (lap.maxSpeedMps * 1000.0).roundToInt().coerceIn(0, 65534))
            body.write(buildData(4, ByteBuffer.allocate(57).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(lEndTs.toInt()).putInt(lStartTs.toInt())
                .putInt(lElapsedMs.toInt()).putInt(lTimerMs.toInt())
                .putInt(lDistCm.toInt()).putInt(lStrides)
                .putInt(lAvgSpd).putInt(lMaxSpd)
                .putShort(lapIdx.toShort()).putShort(lap.caloriesKcal.coerceIn(0, 65534).toShort())
                .putShort(lAvgSpd.toShort()).putShort(lMaxSpd.toShort())
                .putShort((lap.avgPower ?: FitConstants.UINT16_INVALID).toShort())
                .putShort((lap.maxPower ?: FitConstants.UINT16_INVALID).toShort())
                .putShort(lap.ascentM.roundToInt().coerceIn(0, 65534).toShort())
                .putShort(lap.descentM.roundToInt().coerceIn(0, 65534).toShort())
                .put(9).put(1)
                .put((lap.avgHr ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.maxHr ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.avgCadence ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.maxCadence ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.lapTrigger and 0xFF).toByte())
                .put(session.sport.toByte()).put(session.subSport.toByte())
                .array()))
        }

        // 7. session
        body.write(buildDef(5, FitConstants.MESG_SESSION, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(2, 4, FitConstants.FIT_UINT32),
            Triple(7, 4, FitConstants.FIT_UINT32),
            Triple(8, 4, FitConstants.FIT_UINT32),
            Triple(9, 4, FitConstants.FIT_UINT32),
            Triple(10, 4, FitConstants.FIT_UINT32),
            Triple(41, 4, FitConstants.FIT_UINT32),
            Triple(124, 4, FitConstants.FIT_UINT32),
            Triple(125, 4, FitConstants.FIT_UINT32),
            Triple(254, 2, FitConstants.FIT_UINT16),
            Triple(11, 2, FitConstants.FIT_UINT16),
            Triple(14, 2, FitConstants.FIT_UINT16),
            Triple(15, 2, FitConstants.FIT_UINT16),
            Triple(20, 2, FitConstants.FIT_UINT16),
            Triple(21, 2, FitConstants.FIT_UINT16),
            Triple(22, 2, FitConstants.FIT_UINT16),
            Triple(23, 2, FitConstants.FIT_UINT16),
            Triple(25, 2, FitConstants.FIT_UINT16),
            Triple(26, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(5, 1, FitConstants.FIT_ENUM),
            Triple(6, 1, FitConstants.FIT_ENUM),
            Triple(16, 1, FitConstants.FIT_UINT8),
            Triple(17, 1, FitConstants.FIT_UINT8),
            Triple(18, 1, FitConstants.FIT_UINT8),
            Triple(19, 1, FitConstants.FIT_UINT8),
            Triple(28, 1, FitConstants.FIT_ENUM),
            Triple(110, 24, FitConstants.FIT_STRING),
        )))
        body.write(buildData(5, ByteBuffer.allocate(89).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(endFitTs.toInt()).putInt(startFitTs.toInt())
            .putInt(elapsedMs.toInt()).putInt(timerMs.toInt())
            .putInt(totalDistCm.toInt()).putInt(totalStrides)
            .putInt(totalWorkJ)
            .putInt(avgSpeedMms).putInt(maxSpeedMms)
            .putShort(0).putShort(totalKcal.toShort())
            .putShort(avgSpeedMms.toShort()).putShort(maxSpeedMms.toShort())
            .putShort(avgPwr.toShort()).putShort(maxPwr.toShort())
            .putShort(totalAsc.toShort()).putShort(totalDesc.toShort())
            .putShort(0).putShort(1)
            .put(8).put(1).put(session.sport.toByte()).put(session.subSport.toByte())
            .put(avgHr.toByte()).put(maxHr.toByte())
            .put(avgCad.toByte()).put(maxCad.toByte())
            .put(0).put(namePadded)
            .array()))

        // 8. activity
        body.write(buildDef(6, FitConstants.MESG_ACTIVITY, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(0, 4, FitConstants.FIT_UINT32),
            Triple(5, 4, FitConstants.FIT_UINT32),
            Triple(1, 2, FitConstants.FIT_UINT16),
            Triple(2, 1, FitConstants.FIT_ENUM),
            Triple(3, 1, FitConstants.FIT_ENUM),
            Triple(4, 1, FitConstants.FIT_ENUM),
        )))
        body.write(buildData(6, ByteBuffer.allocate(17).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(endFitTs.toInt()).putInt(timerMs.toInt()).putInt(localEndFitTs.toInt())
            .putShort(1).put(0).put(26).put(1)
            .array()))

        return wrapWithHeaderAndCrc(body.toByteArray())
    }

    fun encodeCyclingFitBytes(session: CyclingSessionSummary): ByteArray {
        val body = ByteArrayOutputStream()
        val startFitTs = unixToFitTimestamp(session.startUnixTs)
        var endFitTs = max(startFitTs + 1L, unixToFitTimestamp(session.endUnixTs))

        // 1. file_id
        body.write(buildDef(0, FitConstants.MESG_FILE_ID, listOf(
            Triple(3, 4, FitConstants.FIT_UINT32Z),
            Triple(4, 4, FitConstants.FIT_UINT32),
            Triple(1, 2, FitConstants.FIT_UINT16),
            Triple(2, 2, FitConstants.FIT_UINT16),
            Triple(5, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_ENUM),
        )))
        body.write(buildData(0, ByteBuffer.allocate(15).order(ByteOrder.LITTLE_ENDIAN)
            .putInt((session.garminSerialNumber and 0xFFFFFFFFL).toInt())
            .putInt(startFitTs.toInt())
            .putShort(FitConstants.MANUFACTURER_GARMIN.toShort())
            .putShort(session.garminProductId.toShort())
            .putShort(0).put(4).array()))

        // 2. device_info
        body.write(buildDef(1, FitConstants.MESG_DEVICE_INFO, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(3, 4, FitConstants.FIT_UINT32Z),
            Triple(2, 2, FitConstants.FIT_UINT16),
            Triple(4, 2, FitConstants.FIT_UINT16),
            Triple(5, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_UINT8),
            Triple(25, 1, FitConstants.FIT_ENUM),
        )))
        body.write(buildData(1, ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(startFitTs.toInt())
            .putInt((session.garminSerialNumber and 0xFFFFFFFFL).toInt())
            .putShort(FitConstants.MANUFACTURER_GARMIN.toShort())
            .putShort(session.garminProductId.toShort())
            .putShort(session.garminSoftwareVersion.toShort())
            .put(0).put(5).array()))

        // 2b. sport
        val namePadded = padName24(session.activityName)
        body.write(buildDef(7, FitConstants.MESG_SPORT, listOf(
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(3, 24, FitConstants.FIT_STRING),
        )))
        body.write(buildData(7, ByteBuffer.allocate(26).order(ByteOrder.LITTLE_ENDIAN)
            .put(session.sport.toByte()).put(session.subSport.toByte()).put(namePadded).array()))

        // 3. event — timer start
        body.write(buildDef(2, FitConstants.MESG_EVENT, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(4, 1, FitConstants.FIT_UINT8),
        )))
        body.write(buildData(2, ByteBuffer.allocate(7).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(startFitTs.toInt()).put(0).put(0).put(0).array()))

        // 4. record
        body.write(buildDef(3, FitConstants.MESG_RECORD, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(0, 4, FitConstants.FIT_SINT32),
            Triple(1, 4, FitConstants.FIT_SINT32),
            Triple(5, 4, FitConstants.FIT_UINT32),
            Triple(73, 4, FitConstants.FIT_UINT32),
            Triple(78, 4, FitConstants.FIT_UINT32),
            Triple(6, 2, FitConstants.FIT_UINT16),
            Triple(2, 2, FitConstants.FIT_UINT16),
            Triple(7, 2, FitConstants.FIT_UINT16),
            Triple(9, 2, FitConstants.FIT_SINT16),
            Triple(33, 2, FitConstants.FIT_UINT16),
            Triple(3, 1, FitConstants.FIT_UINT8),
            Triple(4, 1, FitConstants.FIT_UINT8),
            Triple(10, 1, FitConstants.FIT_UINT8),
        )))

        val samples = session.samples.ifEmpty {
            listOf(
                CyclingRecordSample(session.startUnixTs, 0.0, 0.0, 0.0),
                CyclingRecordSample(session.endUnixTs, max(1.0, session.totalTimerS), 0.0, session.totalDistanceM, caloriesKcal = session.totalCaloriesKcal)
            )
        }
        val pendingEvents = session.pauseEvents.sortedBy { it.first }
        var evIdx = 0
        var maxSpeedMms = 0
        val hrValues = mutableListOf<Int>()
        val cadValues = mutableListOf<Int>()
        val pwrValues = mutableListOf<Int>()
        val altValues = mutableListOf<Double>()
        val gradeValues = mutableListOf<Double>()
        val latValues = mutableListOf<Double>()
        val lonValues = mutableListOf<Double>()
        var lastFitTs = startFitTs - 1L

        for (s in samples) {
            while (evIdx < pendingEvents.size && pendingEvents[evIdx].first <= s.unixTimestamp) {
                val evTs = max(startFitTs, unixToFitTimestamp(pendingEvents[evIdx].first))
                val evType = pendingEvents[evIdx].second and 0xFF
                body.write(buildData(2, ByteBuffer.allocate(7).order(ByteOrder.LITTLE_ENDIAN)
                    .putInt(evTs.toInt()).put(0).put(evType.toByte()).put(0).array()))
                evIdx++
            }
            val recTs = max(lastFitTs + 1L, unixToFitTimestamp(s.unixTimestamp))
            lastFitTs = recTs
            val latSc = degToSemicircles(s.latitudeDeg)
            val lonSc = degToSemicircles(s.longitudeDeg)
            if (s.latitudeDeg != null && s.longitudeDeg != null) {
                latValues.add(s.latitudeDeg); lonValues.add(s.longitudeDeg)
            }
            val distCm = max(0L, (s.distanceM * 100.0).roundToLong())
            val speedMms = (max(0.0, s.speedKmh / 3.6) * 1000.0).roundToInt().coerceIn(0, 65534)
            maxSpeedMms = max(maxSpeedMms, speedMms)
            altValues.add(s.altitudeM)
            val altScaled = altToFit(s.altitudeM)
            gradeValues.add(s.gradePct)
            val gradeScaled = gradeToFit(s.gradePct)
            val kcal = s.caloriesKcal.coerceIn(0, 65534)
            val hrByte = if (s.heartRateBpm != null && s.heartRateBpm in 25..250) {
                hrValues.add(s.heartRateBpm); s.heartRateBpm
            } else FitConstants.UINT8_INVALID
            val cadByte = if (s.cadenceRpm != null && s.cadenceRpm in 0..254) {
                if (s.cadenceRpm > 0) cadValues.add(s.cadenceRpm)
                s.cadenceRpm
            } else FitConstants.UINT8_INVALID
            val pwrVal = if (s.powerWatts != null && s.powerWatts >= 0) {
                val p = s.powerWatts.coerceIn(0, 65534); pwrValues.add(p); p
            } else FitConstants.UINT16_INVALID
            val resByte = if (s.resistanceLevel != null && s.resistanceLevel in 0..254) {
                s.resistanceLevel
            } else FitConstants.UINT8_INVALID

            body.write(buildData(3, ByteBuffer.allocate(37).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(recTs.toInt())
                .putInt(latSc).putInt(lonSc)
                .putInt(distCm.toInt())
                .putInt(speedMms).putInt(altScaled)
                .putShort(speedMms.toShort()).putShort(altScaled.toShort())
                .putShort(pwrVal.toShort()).putShort(gradeScaled.toShort())
                .putShort(kcal.toShort())
                .put(hrByte.toByte()).put(cadByte.toByte()).put(resByte.toByte())
                .array()))
        }

        endFitTs = max(endFitTs, lastFitTs)
        val localEndFitTs = endFitTs + localOffsetSeconds(session.endUnixTs)

        // 5. event — timer stop
        body.write(buildData(2, ByteBuffer.allocate(7).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(endFitTs.toInt()).put(0).put(4).put(0).array()))

        val elapsedMs = max(1000L, (session.totalElapsedS * 1000.0).roundToLong())
        val timerMs = max(1000L, (session.totalTimerS * 1000.0).roundToLong())
        val totalDistCm = max(0L, (session.totalDistanceM * 100.0).roundToLong())
        val avgSpeedMps = if (session.totalTimerS > 0.0) session.totalDistanceM / session.totalTimerS else 0.0
        val avgSpeedMms = (avgSpeedMps * 1000.0).roundToInt().coerceIn(0, 65534)
        maxSpeedMms = max(avgSpeedMms, maxSpeedMms)

        val avgHr = if (hrValues.isNotEmpty()) hrValues.average().roundToInt() else FitConstants.UINT8_INVALID
        val maxHr = hrValues.maxOrNull() ?: FitConstants.UINT8_INVALID
        val avgCad = if (cadValues.isNotEmpty()) cadValues.average().roundToInt() else FitConstants.UINT8_INVALID
        val maxCad = cadValues.maxOrNull() ?: FitConstants.UINT8_INVALID
        val avgPwr = if (pwrValues.isNotEmpty()) pwrValues.average().roundToInt() else FitConstants.UINT16_INVALID
        val maxPwr = pwrValues.maxOrNull() ?: FitConstants.UINT16_INVALID

        val npWatts = Physiology.computeNormalizedPower(pwrValues)
        val npFit = npWatts ?: FitConstants.UINT16_INVALID
        var ifFit = FitConstants.UINT16_INVALID
        var tssFit = FitConstants.UINT16_INVALID
        if (npWatts != null && session.ftpWatts != null && session.ftpWatts > 0) {
            val intensity = npWatts / session.ftpWatts.toDouble()
            ifFit = (intensity * 1000.0).roundToInt().coerceIn(0, 65534)
            val tss = (session.totalTimerS * npWatts * intensity) / (session.ftpWatts * 36.0)
            tssFit = (tss * 10.0).roundToInt().coerceIn(0, 65534)
        }

        val totalKcal = session.totalCaloriesKcal.coerceIn(0, 65534)
        val totalAsc = session.totalAscentM.roundToInt().coerceIn(0, 65534)
        val totalDesc = session.totalDescentM.roundToInt().coerceIn(0, 65534)
        val totalWorkJ = when {
            session.totalWorkJoules > 0 -> session.totalWorkJoules
            pwrValues.isNotEmpty() -> pwrValues.sum()
            else -> FitConstants.UINT32_INVALID
        }

        val startLatSc = degToSemicircles(latValues.firstOrNull())
        val startLonSc = degToSemicircles(lonValues.firstOrNull())
        val necLatSc = degToSemicircles(latValues.maxOrNull())
        val necLonSc = degToSemicircles(lonValues.maxOrNull())
        val swcLatSc = degToSemicircles(latValues.minOrNull())
        val swcLonSc = degToSemicircles(lonValues.minOrNull())

        val avgAltFit = altToFit(if (altValues.isNotEmpty()) altValues.average() else null)
        val maxAltFit = altToFit(altValues.maxOrNull())
        val minAltFit = altToFit(altValues.minOrNull())
        val avgGradeFit = gradeToFit(if (gradeValues.isNotEmpty()) gradeValues.average() else null)
        val maxPosGradeFit = gradeToFit(gradeValues.maxOrNull())
        val maxNegGradeFit = gradeToFit(gradeValues.minOrNull())

        // 6. laps
        val lapsToWrite = session.laps.ifEmpty {
            listOf(
                CyclingLapSummary(
                    startUnixTs = session.startUnixTs,
                    endUnixTs = session.endUnixTs,
                    elapsedS = session.totalElapsedS,
                    timerS = session.totalTimerS,
                    distanceM = session.totalDistanceM,
                    caloriesKcal = totalKcal,
                    ascentM = session.totalAscentM,
                    descentM = session.totalDescentM,
                    startLatDeg = latValues.firstOrNull(),
                    startLonDeg = lonValues.firstOrNull(),
                    endLatDeg = latValues.lastOrNull(),
                    endLonDeg = lonValues.lastOrNull(),
                    avgSpeedMps = avgSpeedMps,
                    maxSpeedMps = maxSpeedMms / 1000.0,
                    avgHr = if (avgHr != FitConstants.UINT8_INVALID) avgHr else null,
                    maxHr = if (maxHr != FitConstants.UINT8_INVALID) maxHr else null,
                    avgCadence = if (avgCad != FitConstants.UINT8_INVALID) avgCad else null,
                    maxCadence = if (maxCad != FitConstants.UINT8_INVALID) maxCad else null,
                    avgPower = if (avgPwr != FitConstants.UINT16_INVALID) avgPwr else null,
                    maxPower = if (maxPwr != FitConstants.UINT16_INVALID) maxPwr else null,
                    normalizedPower = npWatts,
                    totalWorkJoules = if (totalWorkJ != FitConstants.UINT32_INVALID) totalWorkJ else 0,
                    lapTrigger = 7,
                )
            )
        }
        body.write(buildDef(4, FitConstants.MESG_LAP, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(2, 4, FitConstants.FIT_UINT32),
            Triple(3, 4, FitConstants.FIT_SINT32),
            Triple(4, 4, FitConstants.FIT_SINT32),
            Triple(5, 4, FitConstants.FIT_SINT32),
            Triple(6, 4, FitConstants.FIT_SINT32),
            Triple(7, 4, FitConstants.FIT_UINT32),
            Triple(8, 4, FitConstants.FIT_UINT32),
            Triple(9, 4, FitConstants.FIT_UINT32),
            Triple(41, 4, FitConstants.FIT_UINT32),
            Triple(110, 4, FitConstants.FIT_UINT32),
            Triple(111, 4, FitConstants.FIT_UINT32),
            Triple(254, 2, FitConstants.FIT_UINT16),
            Triple(11, 2, FitConstants.FIT_UINT16),
            Triple(13, 2, FitConstants.FIT_UINT16),
            Triple(14, 2, FitConstants.FIT_UINT16),
            Triple(19, 2, FitConstants.FIT_UINT16),
            Triple(20, 2, FitConstants.FIT_UINT16),
            Triple(21, 2, FitConstants.FIT_UINT16),
            Triple(22, 2, FitConstants.FIT_UINT16),
            Triple(33, 2, FitConstants.FIT_UINT16),
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(15, 1, FitConstants.FIT_UINT8),
            Triple(16, 1, FitConstants.FIT_UINT8),
            Triple(17, 1, FitConstants.FIT_UINT8),
            Triple(18, 1, FitConstants.FIT_UINT8),
            Triple(24, 1, FitConstants.FIT_ENUM),
            Triple(25, 1, FitConstants.FIT_ENUM),
            Triple(39, 1, FitConstants.FIT_ENUM),
        )))
        lapsToWrite.forEachIndexed { lapIdx, lap ->
            val lStart = unixToFitTimestamp(lap.startUnixTs)
            val lEnd = max(lStart + 1L, unixToFitTimestamp(lap.endUnixTs))
            val lElapsed = max(1000L, (lap.elapsedS * 1000.0).roundToLong())
            val lTimer = max(1000L, (lap.timerS * 1000.0).roundToLong())
            val lDist = max(0L, (lap.distanceM * 100.0).roundToLong())
            val lWork = if (lap.totalWorkJoules > 0) lap.totalWorkJoules else FitConstants.UINT32_INVALID
            val lAvgSpd = (lap.avgSpeedMps * 1000.0).roundToInt().coerceIn(0, 65534)
            val lMaxSpd = max(lAvgSpd, (lap.maxSpeedMps * 1000.0).roundToInt().coerceIn(0, 65534))
            body.write(buildData(4, ByteBuffer.allocate(75).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(lEnd.toInt()).putInt(lStart.toInt())
                .putInt(degToSemicircles(lap.startLatDeg)).putInt(degToSemicircles(lap.startLonDeg))
                .putInt(degToSemicircles(lap.endLatDeg)).putInt(degToSemicircles(lap.endLonDeg))
                .putInt(lElapsed.toInt()).putInt(lTimer.toInt())
                .putInt(lDist.toInt()).putInt(lWork)
                .putInt(lAvgSpd).putInt(lMaxSpd)
                .putShort(lapIdx.toShort())
                .putShort(lap.caloriesKcal.coerceIn(0, 65534).toShort())
                .putShort(lAvgSpd.toShort()).putShort(lMaxSpd.toShort())
                .putShort((lap.avgPower ?: FitConstants.UINT16_INVALID).toShort())
                .putShort((lap.maxPower ?: FitConstants.UINT16_INVALID).toShort())
                .putShort(lap.ascentM.roundToInt().coerceIn(0, 65534).toShort())
                .putShort(lap.descentM.roundToInt().coerceIn(0, 65534).toShort())
                .putShort((lap.normalizedPower ?: FitConstants.UINT16_INVALID).toShort())
                .put(9).put(1)
                .put((lap.avgHr ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.maxHr ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.avgCadence ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.maxCadence ?: FitConstants.UINT8_INVALID).toByte())
                .put((lap.lapTrigger and 0xFF).toByte())
                .put(session.sport.toByte()).put(session.subSport.toByte())
                .array()))
        }

        // 7. session
        body.write(buildDef(5, FitConstants.MESG_SESSION, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(2, 4, FitConstants.FIT_UINT32),
            Triple(3, 4, FitConstants.FIT_SINT32),
            Triple(4, 4, FitConstants.FIT_SINT32),
            Triple(7, 4, FitConstants.FIT_UINT32),
            Triple(8, 4, FitConstants.FIT_UINT32),
            Triple(9, 4, FitConstants.FIT_UINT32),
            Triple(29, 4, FitConstants.FIT_SINT32),
            Triple(30, 4, FitConstants.FIT_SINT32),
            Triple(31, 4, FitConstants.FIT_SINT32),
            Triple(32, 4, FitConstants.FIT_SINT32),
            Triple(48, 4, FitConstants.FIT_UINT32),
            Triple(124, 4, FitConstants.FIT_UINT32),
            Triple(125, 4, FitConstants.FIT_UINT32),
            Triple(126, 4, FitConstants.FIT_UINT32),
            Triple(127, 4, FitConstants.FIT_UINT32),
            Triple(128, 4, FitConstants.FIT_UINT32),
            Triple(254, 2, FitConstants.FIT_UINT16),
            Triple(11, 2, FitConstants.FIT_UINT16),
            Triple(14, 2, FitConstants.FIT_UINT16),
            Triple(15, 2, FitConstants.FIT_UINT16),
            Triple(20, 2, FitConstants.FIT_UINT16),
            Triple(21, 2, FitConstants.FIT_UINT16),
            Triple(22, 2, FitConstants.FIT_UINT16),
            Triple(23, 2, FitConstants.FIT_UINT16),
            Triple(25, 2, FitConstants.FIT_UINT16),
            Triple(26, 2, FitConstants.FIT_UINT16),
            Triple(34, 2, FitConstants.FIT_UINT16),
            Triple(35, 2, FitConstants.FIT_UINT16),
            Triple(36, 2, FitConstants.FIT_UINT16),
            Triple(49, 2, FitConstants.FIT_UINT16),
            Triple(50, 2, FitConstants.FIT_UINT16),
            Triple(71, 2, FitConstants.FIT_UINT16),
            Triple(52, 2, FitConstants.FIT_SINT16),
            Triple(55, 2, FitConstants.FIT_SINT16),
            Triple(56, 2, FitConstants.FIT_SINT16),
            Triple(0, 1, FitConstants.FIT_ENUM),
            Triple(1, 1, FitConstants.FIT_ENUM),
            Triple(5, 1, FitConstants.FIT_ENUM),
            Triple(6, 1, FitConstants.FIT_ENUM),
            Triple(16, 1, FitConstants.FIT_UINT8),
            Triple(17, 1, FitConstants.FIT_UINT8),
            Triple(18, 1, FitConstants.FIT_UINT8),
            Triple(19, 1, FitConstants.FIT_UINT8),
            Triple(28, 1, FitConstants.FIT_ENUM),
            Triple(110, 24, FitConstants.FIT_STRING),
        )))
        body.write(buildData(5, ByteBuffer.allocate(139).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(endFitTs.toInt()).putInt(startFitTs.toInt())
            .putInt(startLatSc).putInt(startLonSc)
            .putInt(elapsedMs.toInt()).putInt(timerMs.toInt()).putInt(totalDistCm.toInt())
            .putInt(necLatSc).putInt(necLonSc).putInt(swcLatSc).putInt(swcLonSc)
            .putInt(totalWorkJ).putInt(avgSpeedMms).putInt(maxSpeedMms)
            .putInt(if (avgAltFit != FitConstants.UINT16_INVALID) avgAltFit else FitConstants.UINT32_INVALID)
            .putInt(if (minAltFit != FitConstants.UINT16_INVALID) minAltFit else FitConstants.UINT32_INVALID)
            .putInt(if (maxAltFit != FitConstants.UINT16_INVALID) maxAltFit else FitConstants.UINT32_INVALID)
            .putShort(0).putShort(totalKcal.toShort())
            .putShort(avgSpeedMms.toShort()).putShort(maxSpeedMms.toShort())
            .putShort(avgPwr.toShort()).putShort(maxPwr.toShort())
            .putShort(totalAsc.toShort()).putShort(totalDesc.toShort())
            .putShort(0).putShort(lapsToWrite.size.toShort())
            .putShort(npFit.toShort()).putShort(tssFit.toShort()).putShort(ifFit.toShort())
            .putShort(avgAltFit.toShort()).putShort(maxAltFit.toShort()).putShort(minAltFit.toShort())
            .putShort(avgGradeFit.toShort()).putShort(maxPosGradeFit.toShort()).putShort(maxNegGradeFit.toShort())
            .put(8).put(1).put(session.sport.toByte()).put(session.subSport.toByte())
            .put(avgHr.toByte()).put(maxHr.toByte()).put(avgCad.toByte()).put(maxCad.toByte())
            .put(0).put(namePadded)
            .array()))

        // 8. activity
        body.write(buildDef(6, FitConstants.MESG_ACTIVITY, listOf(
            Triple(253, 4, FitConstants.FIT_UINT32),
            Triple(0, 4, FitConstants.FIT_UINT32),
            Triple(5, 4, FitConstants.FIT_UINT32),
            Triple(1, 2, FitConstants.FIT_UINT16),
            Triple(2, 1, FitConstants.FIT_ENUM),
            Triple(3, 1, FitConstants.FIT_ENUM),
            Triple(4, 1, FitConstants.FIT_ENUM),
        )))
        body.write(buildData(6, ByteBuffer.allocate(17).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(endFitTs.toInt()).putInt(timerMs.toInt()).putInt(localEndFitTs.toInt())
            .putShort(1).put(0).put(26).put(1).array()))

        return wrapWithHeaderAndCrc(body.toByteArray())
    }

    fun saveCyclingFitFile(session: CyclingSessionSummary, outputDir: File): File {
        outputDir.mkdirs()
        val dtStr = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US)
            .format(Date((session.startUnixTs * 1000.0).toLong()))
        val prefix = when (session.subSport) {
            FitConstants.SUB_SPORT_INDOOR_CYCLING -> "indoor_ride"
            FitConstants.SUB_SPORT_VIRTUAL_ACTIVITY -> "virtual_ride"
            else -> "cycling_ride"
        }
        val file = File(outputDir, "${prefix}_$dtStr.fit")
        file.writeBytes(encodeCyclingFitBytes(session))
        return file
    }

    fun saveWalkFitFile(session: WalkSessionSummary, outputDir: File): File {
        outputDir.mkdirs()
        val dtStr = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US)
            .format(Date((session.startUnixTs * 1000.0).toLong()))
        val prefix = when (session.sport) {
            FitConstants.SPORT_ROWING -> "indoor_rowing"
            FitConstants.SPORT_WALKING -> "virtual_walk"
            else -> "virtual_run"
        }
        val file = File(outputDir, "${prefix}_$dtStr.fit")
        file.writeBytes(encodeWalkFitBytes(session))
        return file
    }

    // -----------------------------------------------------------------------
    // Lightweight Pure-Kotlin FIT Summary & Power-by-Grade Readers
    // -----------------------------------------------------------------------
    private fun decodeField(data: ByteArray, offset: Int, size: Int, baseType: Int, littleEndian: Boolean): Any? {
        if (baseType == FitConstants.FIT_STRING) {
            var end = offset
            while (end < offset + size && data[end] != 0.toByte()) end++
            return String(data, offset, end - offset, StandardCharsets.UTF_8).trim()
        }
        val order = if (littleEndian) ByteOrder.LITTLE_ENDIAN else ByteOrder.BIG_ENDIAN
        val bb = ByteBuffer.wrap(data, offset, size).order(order)
        return when (baseType) {
            0x00, 0x02, 0x0D -> if (size == 1) { val v = bb.get().toInt() and 0xFF; if (v == 0xFF) null else v.toLong() } else null
            0x01 -> if (size == 1) { val v = bb.get().toInt(); if (v == 0x7F) null else v.toLong() } else null
            0x0A -> if (size == 1) { val v = bb.get().toInt() and 0xFF; if (v == 0) null else v.toLong() } else null
            0x83 -> if (size == 2) { val v = bb.short.toInt(); if (v == 0x7FFF) null else v.toLong() } else null
            0x84 -> if (size == 2) { val v = bb.short.toInt() and 0xFFFF; if (v == 0xFFFF) null else v.toLong() } else null
            0x8B -> if (size == 2) { val v = bb.short.toInt() and 0xFFFF; if (v == 0) null else v.toLong() } else null
            0x85 -> if (size == 4) { val v = bb.int; if (v == 0x7FFFFFFF) null else v.toLong() } else null
            0x86 -> if (size == 4) { val v = bb.int.toLong() and 0xFFFFFFFFL; if (v == 0xFFFFFFFFL) null else v } else null
            0x8C -> if (size == 4) { val v = bb.int.toLong() and 0xFFFFFFFFL; if (v == 0L) null else v } else null
            else -> null
        }
    }

    private data class MesgDef(val globalNum: Int, val littleEndian: Boolean, val fields: List<Triple<Int, Int, Int>>, val devBytes: Int)

    private fun iterateFit(data: ByteArray, onMessage: (Int, Map<Int, Any>) -> Unit, wantedGlobals: Set<Int>) {
        if (data.size < 14) return
        val hdrSize = data[0].toInt() and 0xFF
        if (hdrSize < 12 || hdrSize > data.size) return
        if (data[8] != '.'.code.toByte() || data[9] != 'F'.code.toByte() || data[10] != 'I'.code.toByte() || data[11] != 'T'.code.toByte()) return
        val dataSize = ByteBuffer.wrap(data, 4, 4).order(ByteOrder.LITTLE_ENDIAN).int.toLong() and 0xFFFFFFFFL
        val endPos = min(data.size.toLong(), hdrSize + dataSize).toInt()
        var pos = hdrSize
        val defs = HashMap<Int, MesgDef>()

        while (pos < endPos) {
            val header = data[pos++].toInt() and 0xFF
            val isDef: Boolean
            val hasDev: Boolean
            val localNum: Int
            if ((header and 0x80) != 0) {
                localNum = (header ushr 5) and 0x03; isDef = false; hasDev = false
            } else {
                isDef = (header and 0x40) != 0
                hasDev = (header and 0x20) != 0
                localNum = header and 0x0F
            }
            if (isDef) {
                if (pos + 5 > endPos) break
                val littleEndian = (data[pos + 1].toInt() and 0xFF) == 0
                val gNum = ByteBuffer.wrap(data, pos + 2, 2)
                    .order(if (littleEndian) ByteOrder.LITTLE_ENDIAN else ByteOrder.BIG_ENDIAN)
                    .short.toInt() and 0xFFFF
                val numFields = data[pos + 4].toInt() and 0xFF
                pos += 5
                if (pos + numFields * 3 > endPos) break
                val fields = ArrayList<Triple<Int, Int, Int>>(numFields)
                for (i in 0 until numFields) {
                    fields.add(Triple(data[pos].toInt() and 0xFF, data[pos + 1].toInt() and 0xFF, data[pos + 2].toInt() and 0xFF))
                    pos += 3
                }
                var devBytes = 0
                if (hasDev) {
                    if (pos >= endPos) break
                    val numDev = data[pos++].toInt() and 0xFF
                    if (pos + numDev * 3 > endPos) break
                    for (i in 0 until numDev) {
                        devBytes += data[pos + 1].toInt() and 0xFF
                        pos += 3
                    }
                }
                defs[localNum] = MesgDef(gNum, littleEndian, fields, devBytes)
            } else {
                val def = defs[localNum] ?: break
                val totalLen = def.fields.sumOf { it.second } + def.devBytes
                if (pos + totalLen > endPos) break
                if (def.globalNum in wantedGlobals) {
                    val vals = HashMap<Int, Any>()
                    var cur = pos
                    for ((fNum, fSize, fType) in def.fields) {
                        decodeField(data, cur, fSize, fType, def.littleEndian)?.let { vals[fNum] = it }
                        cur += fSize
                    }
                    onMessage(def.globalNum, vals)
                }
                pos += totalLen
            }
        }
    }

    fun readFitSummary(data: ByteArray): FitActivitySummary {
        var sport: Int? = null
        var subSport: Int? = null
        var sportName = ""
        var activityName = ""
        var fileCreatedTs: Double? = null
        var startUnixTs: Double? = null
        var elapsedS = 0.0
        var timerS = 0.0
        var distanceM = 0.0
        var caloriesKcal = 0
        var avgHr: Int? = null
        var maxHr: Int? = null
        var avgPower: Int? = null
        var npWatts: Int? = null
        var ascentM = 0.0

        iterateFit(data, { gNum, vals ->
            when (gNum) {
                FitConstants.MESG_FILE_ID -> {
                    (vals[4] as? Long)?.takeIf { it > 0 }?.let { fileCreatedTs = (it + FitConstants.FIT_EPOCH_OFFSET).toDouble() }
                }
                FitConstants.MESG_SPORT -> {
                    if (sport == null) (vals[0] as? Long)?.let { sport = it.toInt() }
                    if (subSport == null) (vals[1] as? Long)?.let { subSport = it.toInt() }
                    (vals[3] as? String)?.takeIf { it.isNotBlank() }?.let { sportName = it }
                }
                FitConstants.MESG_SESSION -> {
                    (vals[5] as? Long)?.let { sport = it.toInt() }
                    (vals[6] as? Long)?.let { subSport = it.toInt() }
                    (vals[2] as? Long)?.takeIf { it > 0 }?.let { startUnixTs = (it + FitConstants.FIT_EPOCH_OFFSET).toDouble() }
                    (vals[7] as? Long)?.let { elapsedS = it / 1000.0 }
                    (vals[8] as? Long)?.let { timerS = it / 1000.0 }
                    (vals[9] as? Long)?.let { distanceM = it / 100.0 }
                    (vals[11] as? Long)?.let { caloriesKcal = it.toInt() }
                    (vals[16] as? Long)?.let { avgHr = it.toInt() }
                    (vals[17] as? Long)?.let { maxHr = it.toInt() }
                    (vals[20] as? Long)?.let { avgPower = it.toInt() }
                    (vals[34] as? Long)?.let { npWatts = it.toInt() }
                    (vals[22] as? Long)?.let { ascentM = it.toDouble() }
                    (vals[110] as? String)?.takeIf { it.isNotBlank() }?.let { activityName = it }
                }
            }
        }, setOf(FitConstants.MESG_FILE_ID, FitConstants.MESG_SPORT, FitConstants.MESG_SESSION))

        val (mode, label) = when (sport) {
            FitConstants.SPORT_CYCLING -> "bike" to "Bike"
            FitConstants.SPORT_WALKING -> "walk" to "Walk"
            FitConstants.SPORT_RUNNING -> "walk" to "Run"
            FitConstants.SPORT_ROWING -> "row" to "Row"
            FitConstants.SPORT_FITNESS_EQUIPMENT -> "fitness" to "Fitness"
            else -> "other" to "Activity"
        }
        val finalName = activityName.ifBlank { sportName.ifBlank { label } }
        return FitActivitySummary(
            sport = sport,
            subSport = subSport,
            mode = mode,
            sportLabel = label,
            activityName = finalName,
            startUnixTs = startUnixTs ?: fileCreatedTs,
            timerS = timerS,
            elapsedS = elapsedS,
            distanceM = distanceM,
            caloriesKcal = caloriesKcal,
            avgHr = avgHr,
            maxHr = maxHr,
            avgPower = avgPower,
            npWatts = npWatts,
            ascentM = ascentM,
        )
    }

    fun readFitPowerGradeBins(data: ByteArray): FitPowerGradeBins {
        var flatSum = 0.0; var flatN = 0
        var climbSum = 0.0; var climbN = 0; var climbGradeSum = 0.0
        var allSum = 0.0; var allN = 0
        iterateFit(data, { _, vals ->
            val pwr = (vals[7] as? Long)?.toInt()
            val grd = (vals[9] as? Long)?.toInt()
            if (pwr != null && pwr in 20..1500) {
                allSum += pwr; allN++
                if (grd != null) {
                    val gp = grd / 100.0
                    if (gp in -2.0..2.0) { flatSum += pwr; flatN++ }
                    else if (gp >= 3.0) { climbSum += pwr; climbN++; climbGradeSum += gp }
                }
            }
        }, setOf(FitConstants.MESG_RECORD))
        return FitPowerGradeBins(flatSum, flatN, climbSum, climbN, climbGradeSum, allSum, allN)
    }
}

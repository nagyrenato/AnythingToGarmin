package com.anythingtogarmin.app.ble

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import kotlin.math.max
import kotlin.math.roundToInt

object BleUuids {
    val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

    // Standard Bluetooth SIG FTMS (0x1826)
    val FTMS_SERVICE: UUID = UUID.fromString("00001826-0000-1000-8000-00805f9b34fb")
    val FTMS_FEATURE: UUID = UUID.fromString("00002acc-0000-1000-8000-00805f9b34fb")
    val TREADMILL_DATA: UUID = UUID.fromString("00002acd-0000-1000-8000-00805f9b34fb")
    val CROSS_TRAINER_DATA: UUID = UUID.fromString("00002ace-0000-1000-8000-00805f9b34fb")
    val ROWER_DATA: UUID = UUID.fromString("00002ad1-0000-1000-8000-00805f9b34fb")
    val INDOOR_BIKE_DATA: UUID = UUID.fromString("00002ad2-0000-1000-8000-00805f9b34fb")
    val SUPPORTED_SPEED_RANGE: UUID = UUID.fromString("00002ad4-0000-1000-8000-00805f9b34fb")
    val SUPPORTED_INCLINE_RANGE: UUID = UUID.fromString("00002ad5-0000-1000-8000-00805f9b34fb")
    val SUPPORTED_RES_RANGE: UUID = UUID.fromString("00002ad6-0000-1000-8000-00805f9b34fb")
    val FTMS_CONTROL_POINT: UUID = UUID.fromString("00002ad9-0000-1000-8000-00805f9b34fb")
    val FTMS_STATUS: UUID = UUID.fromString("00002ada-0000-1000-8000-00805f9b34fb")

    // Cycling Power (0x1818)
    val CPS_SERVICE: UUID = UUID.fromString("00001818-0000-1000-8000-00805f9b34fb")
    val CPS_MEASUREMENT: UUID = UUID.fromString("00002a63-0000-1000-8000-00805f9b34fb")

    // Decathlon / Domyos Proprietary UART
    val DOMYOS_ISSC_SERVICE: UUID = UUID.fromString("49535343-fe7d-4ae5-8fa9-9fafd205e455")
    val DOMYOS_ISSC_NOTIFY: UUID = UUID.fromString("49535343-1e4d-4bd9-ba61-23c647249616")
    val DOMYOS_ISSC_WRITE: UUID = UUID.fromString("49535343-8841-43f4-a8d4-ecbe34729bb3")
    val DOMYOS_FFF0_SERVICE: UUID = UUID.fromString("0000fff0-0000-1000-8000-00805f9b34fb")
    val DOMYOS_FFF1_NOTIFY: UUID = UUID.fromString("0000fff1-0000-1000-8000-00805f9b34fb")
    val DOMYOS_FFF2_WRITE: UUID = UUID.fromString("0000fff2-0000-1000-8000-00805f9b34fb")

    // Heart Rate (0x180D) & Battery (0x180F)
    val HRS_SERVICE: UUID = UUID.fromString("0000180d-0000-1000-8000-00805f9b34fb")
    val HR_MEASUREMENT: UUID = UUID.fromString("00002a37-0000-1000-8000-00805f9b34fb")
    val BATTERY_LEVEL: UUID = UUID.fromString("00002a19-0000-1000-8000-00805f9b34fb")

    val BIKE_NAME_HINTS = listOf(
        "DOMYOS", "BIKE", "EB900", "EB500", "CHALLENGE", "KICKR", "TACX", "ELITE",
        "DIRETO", "SUITO", "SARIS", "ZWIFT", "WAHOO", "MAGENE", "THINKRIDER",
        "CYCPLUS", "JETBLACK", "STAGES", "SCHWINN", "BOWFLEX", "RENPHO", "YESOUL",
        "MERACH", "FTMS", "TRAINER"
    )
    val TREADMILL_NAME_HINTS = listOf(
        "TREADMILL", "WALK", "PAD", "KINGSMITH", "WALKINGPAD", "UREVO", "SPERAX",
        "FITSHOW", "FS-", "DOMYOS", "HORIZON", "SOLE", "YPOO", "DEERRUN", "FTMS"
    )
    val ROWER_NAME_HINTS = listOf(
        "ROWER", "ROW", "DOMYOS", "WOODY", "DECATHLON", "900", "500",
        "CONCEPT2", "PM5", "MERACH", "FTMS"
    )
    val ELLIPTICAL_NAME_HINTS = listOf(
        "ELLIPT", "CROSS", "CROSSTRAIN", "EL500", "EL520", "EL540", "EL900", "EL120",
        "DOMYOS", "DECATHLON", "MERACH", "SCHWINN", "HORIZON", "PROFORM",
        "NORDIC", "ICONSOLE", "FITSHOW", "SOLE", "BOWFLEX", "FTMS"
    )
    val HR_NAME_HINTS = listOf(
        "VENU", "GARMIN", "HRM", "HEART", "POLAR", "WAHOO", "TICKR", "COOSPO",
        "MAGENE", "COROS", "FORERUNNER", "FENIX", "INSTINCT", "VIVOACTIVE"
    )

    const val DOMYOS_ATT_CHUNK = 20
    val DOMYOS_NOOP_FRAME = byteArrayOf(0xF0.toByte(), 0xAC.toByte(), 0x9C.toByte())
    val DOMYOS_INIT_SEQUENCE: List<ByteArray> = listOf(
        byteArrayOf(0xF0.toByte(), 0xC8.toByte(), 0x01, 0xB9.toByte()),
        byteArrayOf(0xF0.toByte(), 0xC9.toByte(), 0xB9.toByte()),
        byteArrayOf(0xF0.toByte(), 0xA3.toByte(), 0x93.toByte()),
        byteArrayOf(0xF0.toByte(), 0xA4.toByte(), 0x94.toByte()),
        byteArrayOf(0xF0.toByte(), 0xA5.toByte(), 0x95.toByte()),
        byteArrayOf(0xF0.toByte(), 0xAB.toByte(), 0x9B.toByte()),
        byteArrayOf(0xF0.toByte(), 0xC4.toByte(), 0x03, 0xB7.toByte()),
        ByteArray(23).apply {
            this[0] = 0xF0.toByte(); this[1] = 0xAD.toByte()
            for (i in 2..17) this[i] = 0xFF.toByte()
            this[18] = 0x01; this[19] = 0xFF.toByte()
            this[20] = 0xFF.toByte(); this[21] = 0xFF.toByte(); this[22] = 0x8B.toByte()
        },
        ByteArray(27).apply {
            this[0] = 0xF0.toByte(); this[1] = 0xCB.toByte(); this[2] = 0x02; this[3] = 0x00; this[4] = 0x08
            for (i in 5..17) this[i] = 0xFF.toByte()
            this[18] = 0x01; this[19] = 0x00; this[20] = 0x00; this[21] = 0x01
            for (i in 22..25) this[i] = 0xFF.toByte()
            this[26] = 0xB6.toByte()
        },
        byteArrayOf(
            0xF0.toByte(), 0xAD.toByte(), 0xFF.toByte(), 0xFF.toByte(), 0x00, 0x05,
            0xFF.toByte(), 0xFF.toByte(), 0xFF.toByte(), 0xFF.toByte(),
            0xFF.toByte(), 0xFF.toByte(), 0xFF.toByte(), 0x00, 0x00,
            0xFF.toByte(), 0xFF.toByte(), 0xFF.toByte(), 0x01, 0xFF.toByte(),
            0xFF.toByte(), 0xFF.toByte(), 0x94.toByte()
        )
    )
}

class BikeTelemetry {
    @Volatile var protocolUsed: String = "-"
    @Volatile var instSpeedKmh: Double = 0.0
    @Volatile var cadenceRpm: Double = 0.0
    @Volatile var powerWatts: Int? = null
    @Volatile var resistanceLevel: Int? = null
    @Volatile var nativeDistanceM: Int? = null
    @Volatile var bikeHrBpm: Int? = null
    @Volatile var minRes: Double = 1.0
    @Volatile var maxRes: Double = 32.0
    @Volatile var resStep: Double = 1.0
    @Volatile var resIsTenths: Boolean = false
    @Volatile var supportsSimMode: Boolean = false
    @Volatile var supportsTargetRes: Boolean = true
    @Volatile var lastPacketTs: Double = 0.0
}

class TreadmillTelemetry {
    @Volatile var instSpeedKmh: Double = 0.0
    @Volatile var inclinePct: Double? = null
    @Volatile var nativeDistanceM: Int? = null
    @Volatile var nativeSteps: Int? = null
    @Volatile var nativePowerWatts: Int? = null
    @Volatile var treadmillHrBpm: Int? = null
    @Volatile var minSpeedKmh: Double = 0.5
    @Volatile var maxSpeedKmh: Double = 16.0
    @Volatile var minInclinePct: Double = 0.0
    @Volatile var maxInclinePct: Double = 15.0
    @Volatile var lastPacketTs: Double = 0.0
}

class RowerTelemetry {
    @Volatile var strokeRateSpm: Double = 0.0
    @Volatile var nativeStrokes: Int? = null
    @Volatile var nativeDistanceM: Int? = null
    @Volatile var instPace500mS: Double? = null
    @Volatile var instPowerWatts: Int? = null
    @Volatile var nativeLevel: Int? = null
    @Volatile var rowerHrBpm: Int? = null
    @Volatile var lastPacketTs: Double = 0.0
}

class EllipticalTelemetry {
    @Volatile var protocolUsed: String = "-"
    @Volatile var instSpeedKmh: Double = 0.0
    @Volatile var cadenceSpm: Double = 0.0 // steps/min (both feet, ~2x strides/min)
    @Volatile var nativeStrides: Double? = null
    @Volatile var nativeDistanceM: Int? = null
    @Volatile var inclinePct: Double? = null
    @Volatile var instPowerWatts: Int? = null
    @Volatile var nativeLevel: Int? = null
    @Volatile var ellipticalHrBpm: Int? = null
    @Volatile var lastPacketTs: Double = 0.0
}

object FtmsParsers {
    private fun u16(raw: ByteArray, offset: Int): Int =
        (raw[offset].toInt() and 0xFF) or ((raw[offset + 1].toInt() and 0xFF) shl 8)

    private fun s16(raw: ByteArray, offset: Int): Int =
        u16(raw, offset).toShort().toInt()

    private fun u24(raw: ByteArray, offset: Int): Int =
        (raw[offset].toInt() and 0xFF) or
            ((raw[offset + 1].toInt() and 0xFF) shl 8) or
            ((raw[offset + 2].toInt() and 0xFF) shl 16)

    fun parseFtmsIndoorBikeData(raw: ByteArray, tel: BikeTelemetry, nowS: Double = System.currentTimeMillis() / 1000.0) {
        if (raw.size < 2) return
        tel.protocolUsed = "FTMS 0x2AD2 (Indoor Bike)"
        tel.lastPacketTs = nowS
        val flags = u16(raw, 0)
        var offset = 2

        if ((flags and (1 shl 0)) == 0 && raw.size >= offset + 2) {
            val rawSpd = u16(raw, offset); offset += 2
            if (rawSpd != 0xFFFF) tel.instSpeedKmh = rawSpd / 100.0
        }
        if ((flags and (1 shl 1)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 2)) != 0 && raw.size >= offset + 2) {
            val rawCad = u16(raw, offset); offset += 2
            if (rawCad != 0xFFFF) tel.cadenceRpm = rawCad / 2.0
        }
        if ((flags and (1 shl 3)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 4)) != 0 && raw.size >= offset + 3) {
            val rawDist = u24(raw, offset); offset += 3
            if (rawDist != 0xFFFFFF) tel.nativeDistanceM = rawDist
        }
        if ((flags and (1 shl 5)) != 0 && raw.size >= offset + 2) {
            val rawRes = s16(raw, offset); offset += 2
            if (rawRes != 0x7FFF && rawRes >= 0) {
                val lvl = if (rawRes > 40) (rawRes / 10.0).roundToInt() else rawRes
                tel.resistanceLevel = max(1, lvl)
            }
        }
        if ((flags and (1 shl 6)) != 0 && raw.size >= offset + 2) {
            val rawPwr = s16(raw, offset); offset += 2
            if (rawPwr != 0x7FFF && rawPwr >= 0) tel.powerWatts = rawPwr
        }
        if ((flags and (1 shl 7)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 8)) != 0 && raw.size >= offset + 5) offset += 5
        if ((flags and (1 shl 9)) != 0 && raw.size >= offset + 1) {
            val hr = raw[offset].toInt() and 0xFF
            if (hr in 25..240) tel.bikeHrBpm = hr
        }
    }

    fun parseFtmsTreadmillData(raw: ByteArray, tel: TreadmillTelemetry, nowS: Double = System.currentTimeMillis() / 1000.0) {
        if (raw.size < 2) return
        tel.lastPacketTs = nowS
        val flags = u16(raw, 0)
        var offset = 2

        if ((flags and (1 shl 0)) == 0 && raw.size >= offset + 2) {
            val rawSpd = u16(raw, offset); offset += 2
            if (rawSpd != 0xFFFF) tel.instSpeedKmh = (rawSpd / 100.0)
        }
        if ((flags and (1 shl 1)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 2)) != 0 && raw.size >= offset + 3) {
            val rawD = u24(raw, offset); offset += 3
            if (rawD != 0xFFFFFF) tel.nativeDistanceM = rawD
        }
        if ((flags and (1 shl 3)) != 0 && raw.size >= offset + 4) {
            val rawInc = s16(raw, offset); offset += 4
            if (rawInc != 0x7FFF) tel.inclinePct = rawInc / 10.0
        }
        if ((flags and (1 shl 4)) != 0 && raw.size >= offset + 4) offset += 4
        if ((flags and (1 shl 5)) != 0 && raw.size >= offset + 1) offset += 1
        if ((flags and (1 shl 6)) != 0 && raw.size >= offset + 1) offset += 1
        if ((flags and (1 shl 7)) != 0 && raw.size >= offset + 5) offset += 5
        if ((flags and (1 shl 8)) != 0 && raw.size >= offset + 1) {
            val hr = raw[offset].toInt() and 0xFF; offset += 1
            if (hr in 25..240) tel.treadmillHrBpm = hr
        }
        if ((flags and (1 shl 9)) != 0 && raw.size >= offset + 1) offset += 1
        if ((flags and (1 shl 10)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 11)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 12)) != 0 && raw.size >= offset + 4) {
            val rawP = s16(raw, offset + 2); offset += 4
            if (rawP != 0x7FFF && rawP >= 0) tel.nativePowerWatts = rawP
        }
        val rem = raw.size - offset
        if (rem >= 2 && (flags and (1 shl 13)) != 0) {
            val rawSt = if (rem == 3) u24(raw, offset) else u16(raw, offset)
            if (rawSt in 1..0xFFFE) tel.nativeSteps = rawSt
        }
    }

    fun parseFtmsRowerData(raw: ByteArray, tel: RowerTelemetry, nowS: Double = System.currentTimeMillis() / 1000.0) {
        if (raw.size < 2) return
        tel.lastPacketTs = nowS
        val flags = u16(raw, 0)
        var offset = 2

        if ((flags and (1 shl 0)) == 0 && raw.size >= offset + 3) {
            val rawSr = raw[offset].toInt() and 0xFF
            val rawSc = u16(raw, offset + 1)
            offset += 3
            if (rawSr != 0xFF) tel.strokeRateSpm = rawSr / 2.0
            if (rawSc != 0xFFFF) tel.nativeStrokes = rawSc
        }
        if ((flags and (1 shl 1)) != 0 && raw.size >= offset + 1) offset += 1
        if ((flags and (1 shl 2)) != 0 && raw.size >= offset + 3) {
            val rawD = u24(raw, offset); offset += 3
            if (rawD != 0xFFFFFF) tel.nativeDistanceM = rawD
        }
        if ((flags and (1 shl 3)) != 0 && raw.size >= offset + 2) {
            val rawP = u16(raw, offset); offset += 2
            if (rawP != 0 && rawP != 0xFFFF) {
                tel.instPace500mS = if (rawP > 600) rawP / 10.0 else rawP.toDouble()
            }
        }
        if ((flags and (1 shl 4)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 5)) != 0 && raw.size >= offset + 2) {
            val rawW = s16(raw, offset); offset += 2
            if (rawW != 0x7FFF && rawW >= 0) tel.instPowerWatts = rawW
        }
        if ((flags and (1 shl 6)) != 0 && raw.size >= offset + 2) offset += 2
        if ((flags and (1 shl 7)) != 0 && raw.size >= offset + 2) {
            val rawR = s16(raw, offset); offset += 2
            if (rawR != 0x7FFF && rawR > 0) {
                tel.nativeLevel = if (rawR > 32) (rawR / 10.0).roundToInt() else rawR
            }
        }
        if ((flags and (1 shl 8)) != 0 && raw.size >= offset + 5) offset += 5
        if ((flags and (1 shl 9)) != 0 && raw.size >= offset + 1) {
            val hr = raw[offset].toInt() and 0xFF
            if (hr in 25..240) tel.rowerHrBpm = hr
        }
    }

    /**
     * Parses Bluetooth SIG FTMS 1.0 Cross Trainer Data (0x2ACE).
     * Note: Cross Trainer Data uses a 24-bit (3-byte) Flags field.
     */
    fun parseFtmsCrossTrainerData(raw: ByteArray, tel: EllipticalTelemetry, nowS: Double = System.currentTimeMillis() / 1000.0) {
        if (raw.size < 3) return
        tel.protocolUsed = "FTMS 0x2ACE (Cross Trainer)"
        tel.lastPacketTs = nowS
        val flags = u24(raw, 0)
        var offset = 3

        // Bit 0: More Data (0 => Instantaneous Speed uint16 0.01 km/h is present)
        if ((flags and (1 shl 0)) == 0 && raw.size >= offset + 2) {
            val rawSpd = u16(raw, offset); offset += 2
            if (rawSpd != 0xFFFF) tel.instSpeedKmh = rawSpd / 100.0
        }
        // Bit 1: Average Speed (uint16)
        if ((flags and (1 shl 1)) != 0 && raw.size >= offset + 2) offset += 2
        // Bit 2: Total Distance (uint24, meters)
        if ((flags and (1 shl 2)) != 0 && raw.size >= offset + 3) {
            val rawD = u24(raw, offset); offset += 3
            if (rawD != 0xFFFFFF) tel.nativeDistanceM = rawD
        }
        // Bit 3: Step Count (Step Per Minute uint16 + Average Step Rate uint16 = 4 bytes)
        if ((flags and (1 shl 3)) != 0 && raw.size >= offset + 4) {
            val rawSpm = u16(raw, offset); offset += 4
            if (rawSpm != 0xFFFF) tel.cadenceSpm = rawSpm.toDouble()
        }
        // Bit 4: Stride Count (uint16, 0.1 strides)
        if ((flags and (1 shl 4)) != 0 && raw.size >= offset + 2) {
            val rawStr = u16(raw, offset); offset += 2
            if (rawStr != 0xFFFF) tel.nativeStrides = rawStr / 10.0
        }
        // Bit 5: Elevation Gain (Positive uint16 + Negative uint16 = 4 bytes)
        if ((flags and (1 shl 5)) != 0 && raw.size >= offset + 4) offset += 4
        // Bit 6: Inclination (sint16, 0.1%) + Ramp Angle Setting (sint16, 0.1 deg) = 4 bytes
        if ((flags and (1 shl 6)) != 0 && raw.size >= offset + 4) {
            val rawInc = s16(raw, offset); offset += 4
            if (rawInc != 0x7FFF) tel.inclinePct = rawInc / 10.0
        }
        // Bit 7: Resistance Level (sint16, 0.1 unitless)
        if ((flags and (1 shl 7)) != 0 && raw.size >= offset + 2) {
            val rawRes = s16(raw, offset); offset += 2
            if (rawRes != 0x7FFF && rawRes > 0) {
                val lvl = if (rawRes > 32) (rawRes / 10.0).roundToInt() else rawRes
                tel.nativeLevel = max(1, lvl)
            }
        }
        // Bit 8: Instantaneous Power (sint16, W)
        if ((flags and (1 shl 8)) != 0 && raw.size >= offset + 2) {
            val rawPwr = s16(raw, offset); offset += 2
            if (rawPwr != 0x7FFF && rawPwr >= 0) tel.instPowerWatts = rawPwr
        }
        // Bit 9: Average Power (sint16)
        if ((flags and (1 shl 9)) != 0 && raw.size >= offset + 2) offset += 2
        // Bit 10: Expended Energy (Total uint16 + PerHour uint16 + PerMin uint8 = 5 bytes)
        if ((flags and (1 shl 10)) != 0 && raw.size >= offset + 5) offset += 5
        // Bit 11: Heart Rate (uint8)
        if ((flags and (1 shl 11)) != 0 && raw.size >= offset + 1) {
            val hr = raw[offset].toInt() and 0xFF; offset += 1
            if (hr in 25..240) tel.ellipticalHrBpm = hr
        }
    }

    fun parseHrMeasurement(raw: ByteArray): Pair<Int?, Int?> {
        if (raw.size < 2) return null to null
        val flags = raw[0].toInt() and 0xFF
        var offset = 1
        val hrBpm: Int
        if ((flags and 0x01) != 0) {
            if (raw.size < offset + 2) return null to null
            hrBpm = u16(raw, offset); offset += 2
        } else {
            hrBpm = raw[offset].toInt() and 0xFF; offset += 1
        }
        if ((flags and 0x08) != 0 && raw.size >= offset + 2) offset += 2
        var rrMs: Int? = null
        if ((flags and 0x10) != 0 && raw.size >= offset + 2) {
            val rawRr = u16(raw, offset)
            rrMs = ((rawRr / 1024.0) * 1000.0).roundToInt()
        }
        return if (hrBpm <= 0 || hrBpm >= 255) null to rrMs else hrBpm to rrMs
    }

    fun buildDomyos23ByteAdFrame(levelOrFf: Int = 0xFF): ByteArray {
        val out = ByteArray(23)
        out[0] = 0xF0.toByte()
        out[1] = 0xAD.toByte()
        for (i in 2..9) out[i] = 0xFF.toByte()
        out[10] = (levelOrFf and 0xFF).toByte()
        for (i in 11..16) out[i] = 0xFF.toByte()
        out[17] = 0x00
        out[18] = 0x01
        out[19] = 0xFF.toByte()
        out[20] = 0xFF.toByte()
        out[21] = 0xFF.toByte()
        var sum = 0
        for (i in 0 until 22) sum += (out[i].toInt() and 0xFF)
        out[22] = (sum and 0xFF).toByte()
        return out
    }

    fun buildFtmsSimGradePayload(gradePct: Double): ByteArray {
        val gRaw = (gradePct * 100.0).roundToInt().coerceIn(-2000, 2500)
        return ByteBuffer.allocate(7).order(ByteOrder.LITTLE_ENDIAN)
            .put(0x11)
            .putShort(0)
            .putShort(gRaw.toShort())
            .put(40)
            .put(51)
            .array()
    }

    fun buildFtmsTargetLevelPayload(level: Int, isTenths: Boolean): ByteArray {
        val clamped = level.coerceIn(1, 100)
        val raw = if (isTenths) (clamped * 10).coerceIn(1, 250) else clamped
        return byteArrayOf(0x04, raw.toByte())
    }
}

/**
 * Stateful parser for Decathlon Domyos proprietary 26-byte 0xF0 0xBC UART frames
 * with byte-wise stream resynchronization on checksum mismatch.
 */
class DomyosRxParser {
    private var buf = ByteArray(0)

    data class DomyosFrame(val speedKmh: Double, val cadenceOrSpm: Int, val level: Int)

    fun feed(chunk: ByteArray): List<DomyosFrame> {
        val combined = ByteArray(buf.size + chunk.size)
        System.arraycopy(buf, 0, combined, 0, buf.size)
        System.arraycopy(chunk, 0, combined, buf.size, chunk.size)
        buf = combined
        val results = mutableListOf<DomyosFrame>()
        while (buf.size >= 26) {
            var idx = -1
            for (i in 0 until buf.size - 1) {
                if ((buf[i].toInt() and 0xFF) == 0xF0 && (buf[i + 1].toInt() and 0xFF) == 0xBC) {
                    idx = i; break
                }
            }
            if (idx < 0) {
                buf = buf.copyOfRange(max(0, buf.size - 2), buf.size)
                return results
            }
            if (idx > 0) {
                buf = buf.copyOfRange(idx, buf.size)
            }
            if (buf.size < 26) return results
            var csum = 0
            for (i in 0 until 25) csum += (buf[i].toInt() and 0xFF)
            if ((csum and 0xFF) != (buf[25].toInt() and 0xFF)) {
                buf = buf.copyOfRange(1, buf.size)
                continue
            }
            val rawSpd = ((buf[6].toInt() and 0xFF) shl 8) or (buf[7].toInt() and 0xFF)
            val rpm = buf[9].toInt() and 0xFF
            val lvl = buf[14].toInt() and 0xFF
            results.add(DomyosFrame(rawSpd / 10.0, rpm, lvl))
            buf = buf.copyOfRange(26, buf.size)
        }
        return results
    }

    fun reset() {
        buf = ByteArray(0)
    }
}

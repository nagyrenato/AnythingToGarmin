package com.anythingtogarmin.app.domain

import kotlin.math.atan
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

enum class ActivityMode(val key: String, val label: String) {
    BIKE("bike", "Bike"),
    WALK("walk", "Walk"),
    ROW("row", "Row"),
    ELLIPTICAL("elliptical", "Elliptical");

    companion object {
        fun fromKey(key: String?): ActivityMode =
            entries.firstOrNull { it.key.equals(key, ignoreCase = true) } ?: BIKE
    }
}

enum class RideState {
    IDLE, RIDING, PAUSED, FINISHED
}

data class RiderSettings(
    val weightKg: Double = 85.0,
    val bikeWeightKg: Double = 8.5,
    val heightCm: Double = 188.0,
    val age: Int = 32,
    val sex: String = "male", // "male" | "female"
    val ftpWatts: Int = 230,
    val maxHrBpm: Int = 190,
    val sportMode: String = "virtual", // "virtual" | "road"
    val resistanceMode: String = "level", // "level" | "auto" | "sim"
    val difficultyPct: Double = 50.0,
    val baseLevel: Int = 18,
    val gradeSensitivity: Double = 1.0,
    val minLevel: Int = 1,
    val maxLevel: Int = 32,
    val autoLapKm: Double = 0.0,
    val autoStart: Boolean = true,
    val autoPause: Boolean = true,
    val autoPauseDelayS: Int = 8,
    val preferredBike: String = "",
    val preferredTreadmill: String = "",
    val preferredRower: String = "",
    val preferredElliptical: String = "",
    val preferredHr: String = "VENU 4",
) {
    fun preferredEquipmentFor(mode: ActivityMode): String = when (mode) {
        ActivityMode.BIKE -> preferredBike
        ActivityMode.WALK -> preferredTreadmill
        ActivityMode.ROW -> preferredRower
        ActivityMode.ELLIPTICAL -> preferredElliptical
    }

    fun withPreferredEquipment(mode: ActivityMode, ident: String): RiderSettings = when (mode) {
        ActivityMode.BIKE -> copy(preferredBike = ident.take(60))
        ActivityMode.WALK -> copy(preferredTreadmill = ident.take(60))
        ActivityMode.ROW -> copy(preferredRower = ident.take(60))
        ActivityMode.ELLIPTICAL -> copy(preferredElliptical = ident.take(60))
    }

    fun sanitized(): RiderSettings = copy(
        weightKg = weightKg.coerceIn(30.0, 250.0),
        bikeWeightKg = bikeWeightKg.coerceIn(3.0, 40.0),
        heightCm = heightCm.coerceIn(100.0, 250.0),
        age = age.coerceIn(12, 100),
        sex = if (sex.equals("female", ignoreCase = true)) "female" else "male",
        ftpWatts = ftpWatts.coerceIn(50, 600),
        maxHrBpm = maxHrBpm.coerceIn(100, 230),
        sportMode = if (sportMode == "road") "road" else "virtual",
        resistanceMode = if (resistanceMode in listOf("level", "auto", "sim")) resistanceMode else "level",
        difficultyPct = difficultyPct.coerceIn(0.0, 200.0),
        baseLevel = baseLevel.coerceIn(1, 32),
        gradeSensitivity = gradeSensitivity.coerceIn(0.0, 5.0),
        minLevel = minLevel.coerceIn(1, 32),
        maxLevel = maxLevel.coerceIn(1, 32),
        autoLapKm = autoLapKm.coerceIn(0.0, 200.0),
        autoPauseDelayS = autoPauseDelayS.coerceIn(3, 60),
    )
}

object CyclingPhysics {
    private const val G = 9.80665

    /**
     * Realistic piecewise downhill damping: true 1.0x gravity on all climbs
     * and gentle false flats (down to -3%), tapering to 0.50x beyond -3%.
     */
    fun effectiveCyclingGradePct(gradePct: Double): Double {
        if (gradePct >= -3.0) return gradePct
        return -3.0 + (gradePct + 3.0) * 0.50
    }

    /**
     * Solves outdoor cycling steady-state speed (m/s) from power (W) and grade (%)
     * calibrated to Martin et al. (1998) for a casual rider on the hoods.
     */
    fun solveCyclingSpeedMps(
        powerWatts: Double,
        gradePct: Double,
        totalMassKg: Double = 93.5,
        crr: Double = 0.005,
        cda: Double = 0.43,
        rho: Double = 1.225,
    ): Double {
        val effPower = max(0.0, powerWatts) * 0.97
        val effGrade = effectiveCyclingGradePct(gradePct).coerceIn(-20.0, 25.0)
        val theta = atan(effGrade / 100.0)
        val fRollGrav = totalMassKg * G * (sin(theta) + crr * cos(theta))
        val kAero = 0.5 * rho * cda

        if (effPower <= 1.0) {
            return if (fRollGrav < 0.0) min(16.0, sqrt(-fRollGrav / kAero)) else 0.0
        }

        var lo = if (fRollGrav < 0.0) sqrt(-fRollGrav / (3.0 * kAero)) else 0.0
        var hi = max(lo + 1.0, 25.0)
        while ((kAero * hi * hi * hi + fRollGrav * hi - effPower) < 0.0 && hi < 40.0) {
            hi *= 1.5
        }
        repeat(32) {
            val mid = 0.5 * (lo + hi)
            if ((kAero * mid * mid * mid + fRollGrav * mid - effPower) < 0.0) {
                lo = mid
            } else {
                hi = mid
            }
        }
        return (0.5 * (lo + hi)).coerceIn(0.4, 18.0)
    }

    /**
     * Advances cycling speed (m/s) over dt via Newtonian force integration:
     *   m_eff * dv/dt = F_drive - F_grav - F_roll - F_aero
     */
    fun stepCyclingSpeedMps(
        curVMps: Double,
        powerWatts: Double,
        gradePct: Double,
        dt: Double,
        totalMassKg: Double = 93.5,
        crr: Double = 0.005,
        cda: Double = 0.43,
        rho: Double = 1.225,
    ): Double {
        val effPower = max(0.0, powerWatts) * 0.97
        val effGrade = effectiveCyclingGradePct(gradePct).coerceIn(-20.0, 25.0)
        val theta = atan(effGrade / 100.0)
        val fGrav = totalMassKg * G * sin(theta)
        val fRollMag = totalMassKg * G * crr * cos(theta)
        val kAero = 0.5 * rho * cda
        val mEff = totalMassKg + 1.45
        val vCap = if (effPower > 1.0) 18.0 else 16.0

        var v = max(0.0, curVMps)
        val substeps = 4
        val subDt = dt / substeps
        repeat(substeps) {
            val fDrive = if (effPower > 1.0) min(240.0, effPower / max(v, 0.25)) else 0.0
            if (v <= 0.01 && (fDrive - fGrav) <= fRollMag) {
                v = 0.0
                return@repeat
            }
            val fNet = fDrive - fGrav - fRollMag - kAero * (v * v)
            var vNext = max(0.0, v + (fNet / mEff) * subDt)
            if (vNext > vCap) {
                vNext = if (v > vCap) max(vCap, v - 2.0 * subDt) else vCap
            }
            v = vNext
        }
        if (effPower <= 1.0 && v < 0.15 && (fGrav + fRollMag) >= 0.0) {
            return 0.0
        }
        return v
    }

    /**
     * Computes desired discrete resistance level for a road grade (%) using
     * exact 0.6x downhill damping matching the bike controller.
     */
    fun desiredResistanceLevel(
        gradePct: Double,
        settings: RiderSettings,
        manualOffset: Int = 0,
    ): Pair<Double, Double> {
        val effGrade = (gradePct * (settings.difficultyPct / 100.0)).coerceIn(-15.0, 20.0)
        val gradeForLvl = if (effGrade < 0.0) effGrade * 0.6 else effGrade
        val desired = settings.baseLevel + gradeForLvl * settings.gradeSensitivity + manualOffset
        val clamped = desired.coerceIn(settings.minLevel.toDouble(), settings.maxLevel.toDouble())
        return effGrade to clamped
    }
}

package com.anythingtogarmin.app.domain

import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt

object Physiology {
    /** Mifflin-St Jeor resting metabolic rate in kcal/s. */
    fun mifflinBmrPerSec(
        weightKg: Double = 85.0,
        heightCm: Double = 188.0,
        age: Int = 32,
        sex: String = "male",
    ): Double {
        val sexOffset = if (sex.equals("female", ignoreCase = true)) -161.0 else 5.0
        val bmrDay = 10.0 * weightKg + 6.25 * heightCm - 5.0 * age + sexOffset
        return max(0.011, bmrDay / 86400.0)
    }

    /** Physiological cycling calorie burn (kcal/s) blending mechanical work & Keytel (2005) HR. */
    fun computeCyclingKcalPerSec(
        powerWatts: Double,
        hrBpm: Int?,
        weightKg: Double = 85.0,
        heightCm: Double = 188.0,
        age: Int = 32,
        sex: String = "male",
    ): Double {
        val bmrPerS = mifflinBmrPerSec(weightKg, heightCm, age, sex)
        val mechKcalS = (max(0.0, powerWatts) / 0.24) / 4184.0
        if (hrBpm != null && hrBpm >= 75) {
            val keytelMin = if (sex.equals("female", ignoreCase = true)) {
                (-20.4022 + 0.4472 * hrBpm - 0.1263 * weightKg + 0.0740 * age) / 4.184
            } else {
                (-55.0969 + 0.6309 * hrBpm + 0.1988 * weightKg + 0.2017 * age) / 4.184
            }
            val hrKcalS = max(bmrPerS, keytelMin / 60.0)
            return if (powerWatts > 15.0) {
                0.65 * (mechKcalS + bmrPerS) + 0.35 * hrKcalS
            } else {
                hrKcalS
            }
        }
        return max(bmrPerS, mechKcalS + bmrPerS)
    }

    fun estimateTreadmillWatts(
        speedKmh: Double,
        inclinePct: Double,
        weightKg: Double = 85.0,
    ): Int {
        if (speedKmh < 0.3) return 0
        val vMps = speedKmh / 3.6
        val grade = max(-0.10, inclinePct / 100.0)
        return (weightKg * vMps * 0.85 + weightKg * 9.81 * vMps * max(0.0, grade))
            .roundToInt()
            .coerceIn(0, 1500)
    }

    fun estimateWalkKcalPerSec(
        speedKmh: Double,
        inclinePct: Double,
        weightKg: Double = 85.0,
        hrBpm: Int? = null,
        heightCm: Double = 188.0,
        running: Boolean = false,
        age: Int = 32,
        sex: String = "male",
    ): Double {
        if (speedKmh < 0.2) return 0.0
        val bmrS = mifflinBmrPerSec(weightKg, heightCm, age, sex)
        val vMMin = (speedKmh * 1000.0) / 60.0
        val grade = max(0.0, inclinePct / 100.0)
        val vo2 = if (running || speedKmh >= 7.5) {
            0.2 * vMMin + 0.9 * vMMin * grade
        } else {
            0.1 * vMMin + 1.8 * vMMin * grade
        }
        var netKcalS = (vo2 * weightKg / 200.0) / 60.0
        if (hrBpm != null && hrBpm in 55..220) {
            val expectedHr = 68.0 + speedKmh * 8.5 + max(0.0, inclinePct) * 2.5
            val hrRatio = (hrBpm / max(65.0, expectedHr)).coerceIn(0.75, 1.45)
            netKcalS *= 0.70 + 0.30 * hrRatio
        }
        return max(0.0, bmrS + netKcalS)
    }

    fun estimateWalkCadenceSpm(
        speedKmh: Double,
        heightCm: Double = 188.0,
        running: Boolean = false,
    ): Int {
        if (speedKmh < 0.3) return 0
        val vMMin = (speedKmh * 1000.0) / 60.0
        val strideM = if (running || speedKmh >= 7.5) {
            max(0.70, (heightCm / 100.0) * (0.48 + 0.03 * max(0.0, speedKmh - 7.5)))
        } else {
            max(0.45, (heightCm / 100.0) * (0.365 + 0.012 * speedKmh))
        }
        return (vMMin / strideM).roundToInt().coerceIn(40, 220)
    }

    fun estimateRowingPowerWatts(
        split500mS: Double?,
        strokeRateSpm: Double,
        level: Int,
        maxLevel: Int = 15,
    ): Int {
        if (split500mS != null && split500mS in 50.0..450.0) {
            val vMps = 500.0 / split500mS
            return (2.80 * vMps * vMps * vMps).roundToInt().coerceIn(0, 1500)
        }
        if (strokeRateSpm <= 2.0) return 0
        val clamped = level.coerceIn(1, maxLevel)
        val lvlRatio = (clamped - 1) / max(1.0, (maxLevel - 1).toDouble())
        val baseW = 55.0 + lvlRatio * 175.0
        val spmRatio = strokeRateSpm / 24.0
        return (baseW * (0.65 * spmRatio.pow(1.3) + 0.35 * spmRatio.pow(2.2)))
            .roundToInt()
            .coerceIn(0, 1500)
    }

    fun estimateRowingKcalPerSec(
        powerWatts: Int,
        strokeRateSpm: Double,
        weightKg: Double = 85.0,
        hrBpm: Int? = null,
        heightCm: Double = 188.0,
        age: Int = 32,
        sex: String = "male",
    ): Double {
        if (powerWatts <= 0 && strokeRateSpm < 2.0) return 0.0
        val bmrS = mifflinBmrPerSec(weightKg, heightCm, age, sex)
        var netMech = max(0.0, powerWatts.toDouble()) * 0.001062
        if (hrBpm != null && hrBpm in 50..220) {
            val expectedHr = 68.0 + powerWatts * 0.42
            val hrRatio = (hrBpm / max(65.0, expectedHr)).coerceIn(0.75, 1.45)
            netMech *= 0.70 + 0.30 * hrRatio
        }
        return max(0.0, bmrS + netMech)
    }

    fun estimateEllipticalWatts(
        cadenceSpm: Double,
        speedKmh: Double,
        level: Int = 8,
        maxLevel: Int = 16,
        inclinePct: Double = 0.0,
        weightKg: Double = 85.0,
    ): Int {
        if (cadenceSpm < 10.0 && speedKmh < 0.4) return 0
        val effSpm = if (cadenceSpm >= 10.0) cadenceSpm else max(40.0, speedKmh * 16.0)
        val clamped = level.coerceIn(1, max(1, maxLevel))
        val lvlRatio = (clamped - 1) / max(1.0, (maxLevel - 1).toDouble())
        val baseW = 50.0 + lvlRatio * 180.0 + max(0.0, inclinePct) * 4.5
        val spmRatio = effSpm / 120.0
        val massScale = (weightKg.coerceIn(40.0, 160.0) / 80.0).pow(0.3)
        return (baseW * (0.65 * spmRatio.pow(1.2) + 0.35 * spmRatio.pow(1.8)) * massScale)
            .roundToInt()
            .coerceIn(0, 1500)
    }

    fun estimateEllipticalKcalPerSec(
        powerWatts: Int,
        cadenceSpm: Double,
        speedKmh: Double,
        weightKg: Double = 85.0,
        hrBpm: Int? = null,
        heightCm: Double = 188.0,
        age: Int = 32,
        sex: String = "male",
    ): Double {
        if (powerWatts <= 0 && cadenceSpm < 10.0 && speedKmh < 0.3) return 0.0
        val bmrS = mifflinBmrPerSec(weightKg, heightCm, age, sex)
        val mechKcalS = (max(0.0, powerWatts.toDouble()) / 0.23) / 4184.0
        if (hrBpm != null && hrBpm in 70..220) {
            val keytelMin = if (sex.equals("female", ignoreCase = true)) {
                (-20.4022 + 0.4472 * hrBpm - 0.1263 * weightKg + 0.0740 * age) / 4.184
            } else {
                (-55.0969 + 0.6309 * hrBpm + 0.1988 * weightKg + 0.2017 * age) / 4.184
            }
            val hrKcalS = max(bmrS, keytelMin / 60.0)
            return if (powerWatts > 15) {
                0.50 * (mechKcalS + bmrS) + 0.50 * hrKcalS
            } else {
                hrKcalS
            }
        }
        return max(bmrS, mechKcalS + bmrS)
    }

    /** Standard Coggan 30-second rolling Normalized Power (NP) in Watts. */
    fun computeNormalizedPower(power1Hz: List<Int>): Int? {
        if (power1Hz.isEmpty()) return null
        if (power1Hz.size < 30) {
            val avg = power1Hz.average()
            return if (avg > 0.0) avg.roundToInt() else null
        }
        var windowSum = 0.0
        for (i in 0 until 30) windowSum += power1Hz[i]
        var fourthSum = (windowSum / 30.0).pow(4)
        var count = 1
        for (i in 30 until power1Hz.size) {
            windowSum += power1Hz[i] - power1Hz[i - 30]
            fourthSum += (windowSum / 30.0).pow(4)
            count++
        }
        val mean4 = fourthSum / count
        return if (mean4 > 0.0) max(1, mean4.pow(0.25).roundToInt()) else null
    }
}

package com.anythingtogarmin.app.domain

import kotlin.math.max
import kotlin.math.min

/**
 * Reconciles an integer hardware counter (FTMS treadmill meters/steps or rower
 * meters/strokes) with smooth continuous integration. When the hardware counter
 * advances, total stays locked to machine deltas (with sub-unit interpolation
 * between integer ticks). Falls back cleanly to integration if stalled/absent.
 */
class NativeCounterTracker(
    private val maxStep: Double = 35.0,
    private val stallTimeoutS: Double = 5.0,
) {
    private var lastRaw: Int? = null
    var active: Boolean = false
        private set
    private var lastAdvanceTs: Double = 0.0
    private var nativeTotal: Double = 0.0
    private var subUnit: Double = 0.0

    fun reset(initialRaw: Int? = null) {
        lastRaw = initialRaw
        active = false
        lastAdvanceTs = 0.0
        nativeTotal = 0.0
        subUnit = 0.0
    }

    fun update(
        currentTotal: Double,
        integratedDelta: Double,
        rawVal: Int?,
        nowS: Double,
        isMoving: Boolean,
    ): Double {
        if (rawVal == null) {
            active = false
            return currentTotal + integratedDelta
        }
        val prev = lastRaw
        if (prev == null) {
            lastRaw = rawVal
            nativeTotal = currentTotal
            return currentTotal + integratedDelta
        }

        val deltaRaw = rawVal - prev
        if (deltaRaw > 0 && deltaRaw <= maxStep) {
            if (!active) {
                nativeTotal = currentTotal
                active = true
            }
            nativeTotal += deltaRaw.toDouble()
            subUnit = 0.0
            lastRaw = rawVal
            lastAdvanceTs = nowS
            return nativeTotal
        } else if (deltaRaw < 0 || deltaRaw > maxStep) {
            lastRaw = rawVal
            nativeTotal = currentTotal
            subUnit = 0.0
            return currentTotal + integratedDelta
        }

        if (active) {
            if (isMoving && (nowS - lastAdvanceTs) > stallTimeoutS) {
                active = false
                return currentTotal + integratedDelta
            }
            subUnit = min(0.95, subUnit + max(0.0, integratedDelta))
            return nativeTotal + subUnit
        }
        return currentTotal + integratedDelta
    }
}

package com.anythingtogarmin.app.domain

import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.round

data class WorkoutStep(
    val name: String,
    val kind: String, // "warmup" | "steady" | "work" | "recovery" | "cooldown"
    val durationS: Int,
    val targetPctFtp: Double,
    val targetWatts: Int,
    val targetCadenceRpm: Int,
    val targetLevel: Int,
    val estKcal: Double = 0.0,
    val targetSplit500mS: Double? = null,
) {
    fun toJson(): JSONObject = JSONObject()
        .put("name", name)
        .put("kind", kind)
        .put("duration_s", durationS)
        .put("target_pct_ftp", targetPctFtp)
        .put("target_watts", targetWatts)
        .put("target_cadence_rpm", targetCadenceRpm)
        .put("target_level", targetLevel)
        .put("est_kcal", estKcal).also { o ->
            if (targetSplit500mS != null) o.put("target_split_500m_s", targetSplit500mS)
        }

    companion object {
        fun fromJson(j: JSONObject): WorkoutStep = WorkoutStep(
            name = j.optString("name", "Block"),
            kind = j.optString("kind", "steady"),
            durationS = max(10, j.optInt("duration_s", 60)),
            targetPctFtp = j.optDouble("target_pct_ftp", 0.70),
            targetWatts = max(25, j.optInt("target_watts", 160)),
            targetCadenceRpm = j.optInt("target_cadence_rpm", 85),
            targetLevel = j.optInt("target_level", 18),
            estKcal = j.optDouble("est_kcal", 0.0),
            targetSplit500mS = if (j.has("target_split_500m_s") && !j.isNull("target_split_500m_s")) j.optDouble("target_split_500m_s") else null,
        )
    }
}

data class ActiveWorkoutState(
    val name: String,
    val intensity: String,
    val durationS: Int,
    val elapsedS: Double,
    val remainingS: Double,
    val completed: Boolean,
    val targetKcal: Int,
    val estKcal: Int,
    val stepIdx: Int,
    val stepCount: Int,
    val stepName: String,
    val stepKind: String,
    val stepDurationS: Int,
    val stepElapsedS: Double,
    val stepRemainingS: Double,
    val targetWatts: Int,
    val targetPctFtp: Double,
    val targetCadenceRpm: Int,
    val targetLevel: Int,
    val nextName: String,
    val nextWatts: Int,
    val nextDurationS: Int,
    val targetSplit500mS: Double? = null,
)

data class StructuredWorkout(
    val name: String,
    val intensity: String, // "easy" | "moderate" | "hard" | "intervals"
    val durationS: Int,
    val targetKcal: Int,
    val estKcal: Int,
    val avgTargetWatts: Int,
    val estIf: Double,
    val estTss: Double,
    val note: String,
    val steps: List<WorkoutStep>,
) {
    data class StepPosition(
        val index: Int,
        val step: WorkoutStep,
        val stepElapsedS: Double,
        val stepRemainingS: Double,
    )

    fun stepAt(elapsedS: Double): StepPosition {
        if (steps.isEmpty()) {
            val fb = WorkoutStep("Free Ride", "steady", 60, 0.70, 160, 85, 18, 0.0)
            return StepPosition(0, fb, 0.0, 60.0)
        }
        var acc = 0.0
        for (i in steps.indices) {
            val st = steps[i]
            val end = acc + st.durationS
            if (elapsedS < end || i == steps.lastIndex) {
                val el = (elapsedS - acc).coerceIn(0.0, st.durationS.toDouble())
                val rem = max(0.0, st.durationS - el)
                return StepPosition(i, st, el, rem)
            }
            acc = end
        }
        val last = steps.last()
        return StepPosition(steps.lastIndex, last, last.durationS.toDouble(), 0.0)
    }

    fun toJson(): JSONObject {
        val arr = JSONArray()
        for (s in steps) arr.put(s.toJson())
        return JSONObject()
            .put("name", name)
            .put("intensity", intensity)
            .put("duration_s", durationS)
            .put("target_kcal", targetKcal)
            .put("est_kcal", estKcal)
            .put("avg_target_watts", avgTargetWatts)
            .put("est_if", estIf)
            .put("est_tss", estTss)
            .put("note", note)
            .put("steps", arr)
    }

    companion object {
        fun fromJson(j: JSONObject): StructuredWorkout? {
            val arr = j.optJSONArray("steps") ?: return null
            val list = ArrayList<WorkoutStep>(arr.length())
            for (i in 0 until arr.length()) {
                arr.optJSONObject(i)?.let { list.add(WorkoutStep.fromJson(it)) }
            }
            if (list.isEmpty()) return null
            return StructuredWorkout(
                name = j.optString("name", "Structured Workout"),
                intensity = j.optString("intensity", "moderate"),
                durationS = j.optInt("duration_s", list.sumOf { it.durationS }),
                targetKcal = j.optInt("target_kcal", 0),
                estKcal = j.optInt("est_kcal", 0),
                avgTargetWatts = j.optInt("avg_target_watts", 0),
                estIf = j.optDouble("est_if", 0.0),
                estTss = j.optDouble("est_tss", 0.0),
                note = j.optString("note", ""),
                steps = list,
            )
        }
    }
}

object StructuredWorkoutGenerator {
    private data class RawStep(
        val name: String,
        val kind: String,
        val rawWeight: Double,
        val basePct: Double,
        val cadenceRpm: Int,
    )

    private fun pyRound(x: Double): Int = round(x).toInt()

    fun pctFtpToLevel(targetPctFtp: Double, baseLevel: Int = 18, minLevel: Int = 1, maxLevel: Int = 32): Int {
        // Anchored to the rider's calibrated flat cruising level (baseLevel ~= 80% FTP)
        val raw = baseLevel.toDouble() + (targetPctFtp - 0.80) * 14.0
        return pyRound(raw).coerceIn(minLevel, maxLevel)
    }

    private fun bikeProfile(intens: String): List<Double> = when (intens) {
        "easy" -> listOf(0.55, 0.62, 0.68, 0.75)
        "hard" -> listOf(0.58, 0.78, 0.92, 1.04)
        "intervals" -> listOf(0.54, 0.76, 0.98, 1.15)
        else -> listOf(0.56, 0.70, 0.82, 0.92)
    }

    private fun rowProfile(intens: String): List<Double> = when (intens) {
        "easy" -> listOf(0.62, 0.70, 0.78, 0.86)
        "hard" -> listOf(0.64, 0.88, 1.10, 1.24)
        "intervals" -> listOf(0.60, 0.86, 1.16, 1.38)
        else -> listOf(0.64, 0.80, 0.96, 1.10)
    }

    private fun buildPlayfulBikeSteps(
        style: String,
        intens: String,
        warmupS: Int,
        cooldownS: Int,
        mainS: Int,
        out: MutableList<RawStep>,
    ): String {
        val (base, mid, high, peak) = bikeProfile(intens)
        val half = warmupS / 2
        out.add(RawStep("Warm-Up 1", "warmup", half.toDouble(), 0.52, 84))
        out.add(RawStep("Warm-Up 2", "warmup", (warmupS - half).toDouble(), 0.66, 90))
        val label = when (style) {
            "pyramid" -> {
                val shape = if (mainS >= 900) {
                    listOf(
                        RawStep("Step 1 Up", "steady", 1.0, base, 84),
                        RawStep("Step 2 Up", "work", 1.2, mid, 88),
                        RawStep("Step 3 Up", "work", 1.4, high, 92),
                        RawStep("Peak!", "work", 1.0, peak, 96),
                        RawStep("Step 3 Down", "work", 1.4, high, 90),
                        RawStep("Step 2 Down", "steady", 1.2, mid, 86),
                        RawStep("Step 1 Down", "recovery", 1.0, base, 82),
                    )
                } else {
                    listOf(
                        RawStep("Climb 1", "steady", 1.0, mid, 86),
                        RawStep("Climb 2", "work", 1.2, high, 91),
                        RawStep("Peak!", "work", 1.1, peak, 96),
                        RawStep("Descend 2", "work", 1.2, high, 89),
                        RawStep("Descend 1", "recovery", 1.0, mid, 83),
                    )
                }
                val wSum = shape.sumOf { it.rawWeight }
                shape.forEach { out.add(it.copy(rawWeight = mainS * (it.rawWeight / wSum))) }
                "Pyramid Ride"
            }
            "ramps" -> {
                val nRamps = if (mainS >= 1500) 3 else 2
                val rampS = mainS.toDouble() / nRamps
                for (r in 0 until nRamps) {
                    val tag = "${r + 1}/$nRamps"
                    out.add(RawStep("Ramp $tag · Base", "steady", rampS * 0.24, base, 82))
                    out.add(RawStep("Ramp $tag · Build", "work", rampS * 0.24, mid, 87))
                    out.add(RawStep("Ramp $tag · Push", "work", rampS * 0.20, high, 92))
                    out.add(RawStep("Ramp $tag · Summit", "work", rampS * 0.14, peak, 96))
                    out.add(RawStep("Float $tag", "recovery", rampS * 0.18, max(0.48, base - 0.04), 78))
                }
                "Rolling Ramps"
            }
            "surges" -> {
                val pattern = listOf(
                    RawStep("Cruise Wave", "steady", 2.0, mid, 86),
                    RawStep("Quick Kick", "work", 0.65, peak, 98),
                    RawStep("Float", "recovery", 0.9, base, 80),
                    RawStep("Long Surge", "work", 1.35, high, 92),
                    RawStep("Easy Spin", "recovery", 0.85, base, 79),
                    RawStep("Punch!", "work", 0.5, min(1.20, peak + 0.04), 100),
                    RawStep("Cruise Home", "steady", 1.5, mid, 85),
                )
                val rounds = if (mainS >= 1800) 2 else 1
                val totalW = pattern.sumOf { it.rawWeight } * rounds
                for (rd in 0 until rounds) {
                    val suf = if (rounds > 1) " ${rd + 1}" else ""
                    pattern.forEach { out.add(it.copy(name = "${it.name}$suf", rawWeight = mainS * (it.rawWeight / totalW))) }
                }
                "Rolling Surges"
            }
            else -> {
                val blocks = listOf(
                    RawStep("Steady Opener", "steady", 1.6, mid, 85),
                    RawStep("Climb 1/3", "steady", 0.9, base + (mid - base) * 0.5, 83),
                    RawStep("Climb 2/3", "work", 0.9, high, 89),
                    RawStep("Summit!", "work", 0.7, peak, 95),
                    RawStep("Breathe", "recovery", 0.85, base - 0.04, 78),
                    RawStep("Surge 1", "work", 0.55, min(1.18, peak + 0.02), 98),
                    RawStep("Float", "recovery", 0.55, base, 80),
                    RawStep("Surge 2", "work", 0.75, high, 94),
                    RawStep("Mini-Peak", "work", 0.55, peak, 97),
                    RawStep("Tempo Flush", "steady", 1.35, mid, 86),
                )
                val totalW = blocks.sumOf { it.rawWeight }
                blocks.forEach { out.add(it.copy(rawWeight = mainS * (it.rawWeight / totalW))) }
                "Playful Mix"
            }
        }
        out.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.48, 76))
        return label
    }

    private fun buildPlayfulRowSteps(
        style: String,
        intens: String,
        warmupS: Int,
        cooldownS: Int,
        mainS: Int,
        out: MutableList<RawStep>,
    ): String {
        val (base, mid, high, peak) = rowProfile(intens)
        out.add(RawStep("Warm-Up", "warmup", warmupS.toDouble(), 0.65, 20))
        val label = when (style) {
            "pyramid" -> {
                val shape = if (mainS >= 780) {
                    listOf(
                        RawStep("Step 1 Up", "steady", 1.0, base, 20),
                        RawStep("Step 2 Up", "work", 1.2, mid, 23),
                        RawStep("Step 3 Up", "work", 1.4, high, 26),
                        RawStep("Peak!", "work", 1.0, peak, 29),
                        RawStep("Step 3 Down", "work", 1.4, high, 25),
                        RawStep("Step 2 Down", "steady", 1.2, mid, 22),
                        RawStep("Step 1 Down", "recovery", 1.0, base, 19),
                    )
                } else {
                    listOf(
                        RawStep("Build 1", "steady", 1.0, mid, 22),
                        RawStep("Build 2", "work", 1.25, high, 25),
                        RawStep("Peak!", "work", 1.0, peak, 29),
                        RawStep("Ease 2", "work", 1.25, high, 24),
                        RawStep("Ease 1", "recovery", 1.0, base, 19),
                    )
                }
                val wSum = shape.sumOf { it.rawWeight }
                shape.forEach { out.add(it.copy(rawWeight = mainS * (it.rawWeight / wSum))) }
                "Pyramid Row"
            }
            "ramps" -> {
                val nRamps = if (mainS >= 1200) 3 else 2
                val rampS = mainS.toDouble() / nRamps
                for (r in 0 until nRamps) {
                    val tag = "${r + 1}/$nRamps"
                    out.add(RawStep("Ladder $tag · Base", "steady", rampS * 0.24, base, 20))
                    out.add(RawStep("Ladder $tag · Drive", "work", rampS * 0.24, mid, 23))
                    out.add(RawStep("Ladder $tag · Hard", "work", rampS * 0.20, high, 26))
                    out.add(RawStep("Ladder $tag · Top", "work", rampS * 0.14, peak, 29))
                    out.add(RawStep("Paddle $tag", "recovery", rampS * 0.18, max(0.54, base - 0.06), 18))
                }
                "Ladder Row"
            }
            "surges" -> {
                val pattern = listOf(
                    RawStep("Cruise Row", "steady", 1.8, mid, 22),
                    RawStep("Power 10s", "work", 0.6, peak, 30),
                    RawStep("Loose Paddle", "recovery", 0.85, base, 18),
                    RawStep("Long Drive", "work", 1.3, high, 26),
                    RawStep("Easy Glide", "recovery", 0.8, base, 19),
                    RawStep("Fast Burst", "work", 0.5, min(1.45, peak + 0.05), 31),
                    RawStep("Smooth Finish", "steady", 1.4, mid, 22),
                )
                val rounds = if (mainS >= 1320) 2 else 1
                val totalW = pattern.sumOf { it.rawWeight } * rounds
                for (rd in 0 until rounds) {
                    val suf = if (rounds > 1) " ${rd + 1}" else ""
                    pattern.forEach { out.add(it.copy(name = "${it.name}$suf", rawWeight = mainS * (it.rawWeight / totalW))) }
                }
                "Power Play Row"
            }
            else -> {
                val blocks = listOf(
                    RawStep("Rhythm Opener", "steady", 1.5, mid, 21),
                    RawStep("Ladder 1/3", "steady", 0.85, base, 20),
                    RawStep("Ladder 2/3", "work", 0.85, high, 25),
                    RawStep("Peak Pull!", "work", 0.7, peak, 29),
                    RawStep("Catch Breath", "recovery", 0.85, max(0.54, base - 0.05), 18),
                    RawStep("Sprint Burst", "work", 0.55, min(1.45, peak + 0.04), 30),
                    RawStep("Easy Paddle", "recovery", 0.6, base, 19),
                    RawStep("Negative Split", "work", 1.1, high, 26),
                    RawStep("Final Cruise", "steady", 1.2, mid, 22),
                )
                val totalW = blocks.sumOf { it.rawWeight }
                blocks.forEach { out.add(it.copy(rawWeight = mainS * (it.rawWeight / totalW))) }
                "Playful Mix Row"
            }
        }
        out.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.55, 18))
        return label
    }

    fun generate(
        durationMin: Int,
        intensity: String,
        targetKcal: Int?,
        settings: RiderSettings,
        style: String = "classic",
    ): StructuredWorkout {
        val durMin = durationMin.coerceIn(10, 180)
        val totalS = durMin * 60
        val intens = intensity.lowercase().let {
            if (it in listOf("easy", "moderate", "hard", "intervals")) it else "moderate"
        }
        val stMode = style.lowercase().let {
            if (it in listOf("classic", "pyramid", "ramps", "surges", "mixed")) it else "classic"
        }
        val ftp = max(50, settings.ftpWatts)
        val weightKg = settings.weightKg
        val heightCm = settings.heightCm
        val age = settings.age
        val sex = settings.sex

        val rawSteps = mutableListOf<RawStep>()
        var warmupS = (pyRound((totalS * 0.14) / 30.0) * 30).coerceIn(180, 600)
        var cooldownS = (pyRound((totalS * 0.12) / 30.0) * 30).coerceIn(120, 480)
        if (warmupS + cooldownS >= totalS - 180) {
            warmupS = pyRound((totalS * 0.18) / 30.0) * 30
            cooldownS = pyRound((totalS * 0.15) / 30.0) * 30
        }
        val mainS = max(120, totalS - warmupS - cooldownS)

        val label = if (stMode != "classic") {
            buildPlayfulBikeSteps(stMode, intens, warmupS, cooldownS, mainS, rawSteps)
        } else when (intens) {
            "easy" -> {
                val half = warmupS / 2
                rawSteps.add(RawStep("Warm-Up 1", "warmup", half.toDouble(), 0.50, 82))
                rawSteps.add(RawStep("Warm-Up 2", "warmup", (warmupS - half).toDouble(), 0.58, 86))
                if (mainS >= 1200) {
                    val nBlocks = (mainS / 600).coerceIn(2, 4)
                    val bLen = mainS.toDouble() / nBlocks
                    for (i in 0 until nBlocks) {
                        val pct = if (i % 2 == 0) 0.64 else 0.68
                        val cad = if (i % 2 == 0) 84 else 90
                        rawSteps.add(RawStep("Endurance ${i + 1}/$nBlocks", "steady", bLen, pct, cad))
                    }
                } else {
                    rawSteps.add(RawStep("Steady Z2 Spin", "steady", mainS.toDouble(), 0.65, 86))
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.48, 76))
                "Easy Endurance"
            }
            "moderate" -> {
                val half = warmupS / 2
                rawSteps.add(RawStep("Warm-Up 1", "warmup", half.toDouble(), 0.55, 84))
                rawSteps.add(RawStep("Warm-Up 2", "warmup", (warmupS - half).toDouble(), 0.66, 90))
                val reps = pyRound(mainS / 540.0).coerceIn(2, 5)
                val unitS = mainS.toDouble() / reps
                val recS = max(60.0, pyRound((unitS * 0.28) / 15.0) * 15.0)
                val workS = max(120.0, unitS - recS)
                for (i in 0 until reps) {
                    rawSteps.add(RawStep("Tempo ${i + 1}/$reps", "work", workS, 0.84, 88))
                    if (i < reps - 1) {
                        rawSteps.add(RawStep("Easy Spin ${i + 1}/${reps - 1}", "recovery", recS, 0.60, 82))
                    } else {
                        rawSteps.add(RawStep("Final Cruise", "steady", recS, 0.66, 85))
                    }
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.50, 76))
                "Tempo Builder"
            }
            "hard" -> {
                val half = warmupS / 2
                rawSteps.add(RawStep("Warm-Up 1", "warmup", half.toDouble(), 0.55, 85))
                rawSteps.add(RawStep("Warm-Up 2", "warmup", (warmupS - half).toDouble(), 0.70, 92))
                val reps = pyRound(mainS / 600.0).coerceIn(2, 4)
                val unitS = mainS.toDouble() / reps
                val recS = max(90.0, pyRound((unitS * 0.28) / 15.0) * 15.0)
                val workS = max(180.0, unitS - recS)
                for (i in 0 until reps) {
                    val pct = if (i % 2 == 1 || reps <= 2) 0.94 else 0.90
                    rawSteps.add(RawStep("Threshold ${i + 1}/$reps", "work", workS, pct, 90))
                    if (i < reps - 1) {
                        rawSteps.add(RawStep("Recovery ${i + 1}/${reps - 1}", "recovery", recS, 0.54, 78))
                    } else {
                        rawSteps.add(RawStep("Steady Flush", "steady", recS, 0.60, 82))
                    }
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.48, 75))
                "Sweet Spot & Threshold"
            }
            else -> {
                val w1 = (warmupS * 0.55).toInt()
                val w2 = max(60, warmupS - w1)
                rawSteps.add(RawStep("Warm-Up", "warmup", w1.toDouble(), 0.56, 85))
                rawSteps.add(RawStep("Opener Spin", "warmup", w2.toDouble(), 0.78, 95))
                val pairTarget = when {
                    mainS >= 1500 -> 360.0
                    mainS >= 900 -> 240.0
                    else -> 180.0
                }
                val reps = pyRound(mainS / pairTarget).coerceIn(3, 10)
                val pairS = mainS.toDouble() / reps
                val wS = pairS * 0.5
                val rS = pairS - wS
                for (i in 0 until reps) {
                    rawSteps.add(RawStep("Interval ${i + 1}/$reps", "work", wS, 1.10, 96))
                    rawSteps.add(RawStep("Recovery ${i + 1}/$reps", "recovery", rS, 0.50, 76))
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.46, 74))
                "VO2 Intervals"
            }
        }

        val rawSum = rawSteps.sumOf { it.rawWeight }
        val durs = rawSteps.map { max(30, pyRound((it.rawWeight / rawSum) * totalS)) }.toMutableList()
        if (durs.isNotEmpty()) {
            durs[durs.lastIndex] = max(30, durs.last() + (totalS - durs.sum()))
            val remDiff = totalS - durs.sum()
            if (remDiff != 0) {
                val longestIdx = durs.indices.maxBy { durs[it] }
                durs[longestIdx] = max(30, durs[longestIdx] + remDiff)
            }
        }

        data class EvalResult(val totKcal: Double, val pcts: List<Double>, val kcals: List<Double>)

        fun evalKcal(scale: Double): EvalResult {
            var tot = 0.0
            val pcts = ArrayList<Double>(rawSteps.size)
            val ks = ArrayList<Double>(rawSteps.size)
            for (i in rawSteps.indices) {
                val rs = rawSteps[i]
                val p = when (rs.kind) {
                    "warmup", "cooldown" -> (rs.basePct * (1.0 + (scale - 1.0) * 0.35)).coerceIn(0.40, 0.85)
                    "recovery" -> (rs.basePct * (1.0 + (scale - 1.0) * 0.50)).coerceIn(0.40, 0.78)
                    else -> (rs.basePct * scale).coerceIn(0.42, 1.22)
                }
                val k = Physiology.computeCyclingKcalPerSec(ftp * p, null, weightKg, heightCm, age, sex) * durs[i]
                pcts.add(p); ks.add(k); tot += k
            }
            return EvalResult(tot, pcts, ks)
        }

        var eval = evalKcal(1.0)
        var note = ""
        val desiredKcal = if (targetKcal != null && targetKcal > 0) targetKcal else pyRound(eval.totKcal)

        if (targetKcal != null && targetKcal > 0) {
            val loK = evalKcal(0.55).totKcal
            val hiK = evalKcal(1.30).totKcal
            when {
                desiredKcal > hiK -> {
                    eval = evalKcal(1.30)
                    val kPerMin = eval.totKcal / max(1.0, durMin.toDouble())
                    val needMin = pyRound(desiredKcal / max(1.0, kPerMin))
                    note = "Capped safely at max intensity (~${pyRound(eval.totKcal)} kcal). Extend time to ~$needMin min to hit $desiredKcal kcal."
                }
                desiredKcal < loK -> {
                    eval = evalKcal(0.55)
                    note = "Lowered to gentle recovery floor (~${pyRound(eval.totKcal)} kcal)."
                }
                else -> {
                    var loS = 0.55
                    var hiS = 1.30
                    repeat(20) {
                        val mid = 0.5 * (loS + hiS)
                        if (evalKcal(mid).totKcal < desiredKcal) loS = mid else hiS = mid
                    }
                    eval = evalKcal(0.5 * (loS + hiS))
                    note = "Scaled routine to match ~${pyRound(eval.totKcal)} kcal target."
                }
            }
        }

        val steps = ArrayList<WorkoutStep>(rawSteps.size)
        var pwrSum = 0.0
        val pwr1Hz = ArrayList<Int>(totalS)
        for (i in rawSteps.indices) {
            val rs = rawSteps[i]
            val p = eval.pcts[i]
            val w = max(25, pyRound(ftp * p))
            val lvl = pctFtpToLevel(p, settings.baseLevel, settings.minLevel, settings.maxLevel)
            steps.add(WorkoutStep(rs.name, rs.kind, durs[i], p, w, rs.cadenceRpm, lvl, eval.kcals[i]))
            pwrSum += w * durs[i]
            repeat(durs[i]) { pwr1Hz.add(w) }
        }

        val avgW = pyRound(pwrSum / max(1, totalS))
        val npEst = Physiology.computeNormalizedPower(pwr1Hz) ?: avgW
        val estIf = npEst / max(1.0, ftp.toDouble())
        val estTss = (totalS * npEst * estIf) / (max(1.0, ftp.toDouble()) * 36.0)

        return StructuredWorkout(
            name = "$label ${durMin}m",
            intensity = intens,
            durationS = totalS,
            targetKcal = desiredKcal,
            estKcal = pyRound(eval.totKcal),
            avgTargetWatts = avgW,
            estIf = estIf,
            estTss = estTss,
            note = note,
            steps = steps,
        )
    }

    fun rowEffortToLevel(targetEffort: Double, baseLevel: Int = 1, minLevel: Int = 1, maxLevel: Int = 15): Int {
        // Anchored to the rower's easy floor (baseLevel ~= 0.62 effort) so playful steps visibly climb.
        val raw = baseLevel.toDouble() + (targetEffort - 0.62) * 12.0
        return pyRound(raw).coerceIn(minLevel, maxLevel)
    }

    fun rowWattsToSplit500m(watts: Double): Double {
        val w = max(25.0, watts)
        val vMps = (w / 2.80).pow(1.0 / 3.0)
        return 500.0 / vMps
    }

    fun generateRowing(
        durationMin: Int,
        intensity: String,
        targetKcal: Int?,
        settings: RiderSettings,
        style: String = "classic",
    ): StructuredWorkout {
        val durMin = durationMin.coerceIn(10, 120)
        val totalS = durMin * 60
        val intens = intensity.lowercase().let {
            if (it in listOf("easy", "moderate", "hard", "intervals")) it else "moderate"
        }
        val stMode = style.lowercase().let {
            if (it in listOf("classic", "pyramid", "ramps", "surges", "mixed")) it else "classic"
        }
        val weightKg = settings.weightKg
        val heightCm = settings.heightCm
        val age = settings.age
        val sex = settings.sex
        val baseLvl = settings.rowBaseLevel.coerceIn(1, 15)
        val baseW = max(80, Physiology.estimateRowingPowerWatts(null, 24.0, baseLvl, 15)).toDouble()

        val rawSteps = mutableListOf<RawStep>()
        var warmupS = (pyRound((totalS * 0.14) / 30.0) * 30).coerceIn(150, 420)
        var cooldownS = (pyRound((totalS * 0.12) / 30.0) * 30).coerceIn(120, 360)
        if (warmupS + cooldownS >= totalS - 180) {
            warmupS = pyRound((totalS * 0.18) / 30.0) * 30
            cooldownS = pyRound((totalS * 0.15) / 30.0) * 30
        }
        val mainS = max(120, totalS - warmupS - cooldownS)

        val label = if (stMode != "classic") {
            buildPlayfulRowSteps(stMode, intens, warmupS, cooldownS, mainS, rawSteps)
        } else when (intens) {
            "easy" -> {
                rawSteps.add(RawStep("Warm-Up", "warmup", warmupS.toDouble(), 0.65, 20))
                if (mainS >= 900) {
                    val nBlocks = (mainS / 480).coerceIn(2, 4)
                    val bLen = mainS.toDouble() / nBlocks
                    for (i in 0 until nBlocks) {
                        val eff = if (i % 2 == 0) 0.74 else 0.80
                        val spm = if (i % 2 == 0) 20 else 22
                        rawSteps.add(RawStep("Steady ${i + 1}/$nBlocks", "steady", bLen, eff, spm))
                    }
                } else {
                    rawSteps.add(RawStep("Steady Z2 Row", "steady", mainS.toDouble(), 0.76, 21))
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.55, 18))
                "Easy Row"
            }
            "moderate" -> {
                rawSteps.add(RawStep("Warm-Up", "warmup", warmupS.toDouble(), 0.68, 20))
                val reps = pyRound(mainS / 420.0).coerceIn(2, 5)
                val unitS = mainS.toDouble() / reps
                val recS = max(60.0, pyRound((unitS * 0.28) / 15.0) * 15.0)
                val workS = max(120.0, unitS - recS)
                for (i in 0 until reps) {
                    rawSteps.add(RawStep("Tempo ${i + 1}/$reps", "work", workS, 0.98, 24))
                    if (i < reps - 1) {
                        rawSteps.add(RawStep("Easy Paddle ${i + 1}/${reps - 1}", "recovery", recS, 0.66, 19))
                    } else {
                        rawSteps.add(RawStep("Cruise Finish", "steady", recS, 0.74, 21))
                    }
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.56, 18))
                "Tempo Row"
            }
            "hard" -> {
                rawSteps.add(RawStep("Warm-Up", "warmup", warmupS.toDouble(), 0.70, 21))
                val reps = pyRound(mainS / 480.0).coerceIn(2, 4)
                val unitS = mainS.toDouble() / reps
                val recS = max(90.0, pyRound((unitS * 0.30) / 15.0) * 15.0)
                val workS = max(150.0, unitS - recS)
                for (i in 0 until reps) {
                    val eff = if (i % 2 == 1 || reps <= 2) 1.18 else 1.12
                    rawSteps.add(RawStep("Power ${i + 1}/$reps", "work", workS, eff, 26))
                    if (i < reps - 1) {
                        rawSteps.add(RawStep("Recovery ${i + 1}/${reps - 1}", "recovery", recS, 0.62, 18))
                    } else {
                        rawSteps.add(RawStep("Steady Flush", "steady", recS, 0.70, 20))
                    }
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.55, 18))
                "Power Threshold Row"
            }
            else -> {
                val w1 = (warmupS * 0.6).toInt()
                val w2 = max(60, warmupS - w1)
                rawSteps.add(RawStep("Warm-Up", "warmup", w1.toDouble(), 0.66, 20))
                rawSteps.add(RawStep("Power Opener", "warmup", w2.toDouble(), 0.90, 25))
                val pairTarget = if (mainS >= 900) 180.0 else 120.0
                val reps = pyRound(mainS / pairTarget).coerceIn(3, 10)
                val pairS = mainS.toDouble() / reps
                val wS = pairS * 0.45
                val rS = pairS - wS
                for (i in 0 until reps) {
                    rawSteps.add(RawStep("Sprint ${i + 1}/$reps", "work", wS, 1.32, 30))
                    rawSteps.add(RawStep("Paddle ${i + 1}/$reps", "recovery", rS, 0.58, 18))
                }
                rawSteps.add(RawStep("Cool-Down", "cooldown", cooldownS.toDouble(), 0.54, 18))
                "Row Sprints"
            }
        }

        val rawSum = rawSteps.sumOf { it.rawWeight }
        val durs = rawSteps.map { max(30, pyRound((it.rawWeight / rawSum) * totalS)) }.toMutableList()
        if (durs.isNotEmpty()) {
            durs[durs.lastIndex] = max(30, durs.last() + (totalS - durs.sum()))
            val remDiff = totalS - durs.sum()
            if (remDiff != 0) {
                val longestIdx = durs.indices.maxBy { durs[it] }
                durs[longestIdx] = max(30, durs[longestIdx] + remDiff)
            }
        }

        data class EvalRow(val totKcal: Double, val effs: List<Double>, val kcals: List<Double>)

        fun evalKcal(scale: Double): EvalRow {
            var tot = 0.0
            val effs = ArrayList<Double>(rawSteps.size)
            val ks = ArrayList<Double>(rawSteps.size)
            for (i in rawSteps.indices) {
                val rs = rawSteps[i]
                val p = when (rs.kind) {
                    "warmup", "cooldown" -> (rs.basePct * (1.0 + (scale - 1.0) * 0.35)).coerceIn(0.45, 0.95)
                    "recovery" -> (rs.basePct * (1.0 + (scale - 1.0) * 0.45)).coerceIn(0.45, 0.85)
                    else -> (rs.basePct * scale).coerceIn(0.50, 1.55)
                }
                val w = max(30, pyRound(baseW * p))
                val k = Physiology.estimateRowingKcalPerSec(w, rs.cadenceRpm.toDouble(), weightKg, null, heightCm, age, sex) * durs[i]
                effs.add(p); ks.add(k); tot += k
            }
            return EvalRow(tot, effs, ks)
        }

        var eval = evalKcal(1.0)
        var note = ""
        val desiredKcal = if (targetKcal != null && targetKcal > 0) targetKcal else pyRound(eval.totKcal)

        if (targetKcal != null && targetKcal > 0) {
            val loK = evalKcal(0.55).totKcal
            val hiK = evalKcal(1.45).totKcal
            when {
                desiredKcal > hiK -> {
                    eval = evalKcal(1.45)
                    val kPerMin = eval.totKcal / max(1.0, durMin.toDouble())
                    val needMin = pyRound(desiredKcal / max(1.0, kPerMin))
                    note = "Capped safely at max effort (~${pyRound(eval.totKcal)} kcal). Extend time to ~$needMin min to hit $desiredKcal kcal."
                }
                desiredKcal < loK -> {
                    eval = evalKcal(0.55)
                    note = "Lowered to gentle recovery floor (~${pyRound(eval.totKcal)} kcal)."
                }
                else -> {
                    var loS = 0.55
                    var hiS = 1.45
                    repeat(20) {
                        val mid = 0.5 * (loS + hiS)
                        if (evalKcal(mid).totKcal < desiredKcal) loS = mid else hiS = mid
                    }
                    eval = evalKcal(0.5 * (loS + hiS))
                    note = "Scaled routine to match ~${pyRound(eval.totKcal)} kcal target."
                }
            }
        }

        val steps = ArrayList<WorkoutStep>(rawSteps.size)
        var pwrSum = 0.0
        val pwr1Hz = ArrayList<Int>(totalS)
        for (i in rawSteps.indices) {
            val rs = rawSteps[i]
            val p = eval.effs[i]
            val w = max(30, pyRound(baseW * p))
            val lvl = rowEffortToLevel(p, baseLvl, 1, 15)
            val splitS = pyRound(rowWattsToSplit500m(w.toDouble()) * 10.0) / 10.0
            steps.add(WorkoutStep(rs.name, rs.kind, durs[i], p, w, rs.cadenceRpm, lvl, eval.kcals[i], splitS))
            pwrSum += w * durs[i]
            repeat(durs[i]) { pwr1Hz.add(w) }
        }

        val avgW = pyRound(pwrSum / max(1, totalS))
        val npEst = Physiology.computeNormalizedPower(pwr1Hz) ?: avgW
        val estIf = npEst / max(1.0, baseW)
        val estTss = (totalS * npEst * estIf) / (max(1.0, baseW) * 36.0)

        return StructuredWorkout(
            name = "$label ${durMin}m",
            intensity = intens,
            durationS = totalS,
            targetKcal = desiredKcal,
            estKcal = pyRound(eval.totKcal),
            avgTargetWatts = avgW,
            estIf = estIf,
            estTss = estTss,
            note = note,
            steps = steps,
        )
    }
}

package com.anythingtogarmin.app

import com.anythingtogarmin.app.ble.BikeTelemetry
import com.anythingtogarmin.app.ble.DomyosRxParser
import com.anythingtogarmin.app.ble.FtmsParsers
import com.anythingtogarmin.app.ble.RowerTelemetry
import com.anythingtogarmin.app.ble.TreadmillTelemetry
import com.anythingtogarmin.app.domain.CyclingPhysics
import com.anythingtogarmin.app.domain.NativeCounterTracker
import com.anythingtogarmin.app.domain.Physiology
import com.anythingtogarmin.app.domain.RiderSettings
import com.anythingtogarmin.app.domain.StructuredWorkoutGenerator
import com.anythingtogarmin.app.fit.CyclingRecordSample
import com.anythingtogarmin.app.fit.CyclingSessionSummary
import com.anythingtogarmin.app.fit.FitEncoder
import com.anythingtogarmin.app.fit.WalkRecordSample
import com.anythingtogarmin.app.fit.WalkSessionSummary
import com.anythingtogarmin.app.routing.RouteGeometry
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

class PythonParityTest {
    private fun loadFixtures(): JSONObject {
        val stream = javaClass.classLoader!!.getResourceAsStream("golden_fixtures.json")
        assertNotNull("golden_fixtures.json missing from test resources", stream)
        return JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    private fun hexToBytes(hex: String): ByteArray =
        ByteArray(hex.length / 2) { i -> hex.substring(i * 2, i * 2 + 2).toInt(16).toByte() }

    private fun bytesToHex(bytes: ByteArray): String =
        bytes.joinToString("") { "%02x".format(it.toInt() and 0xFF) }

    @Test
    fun cyclingPhysicsMatchesPythonExactly() {
        val f = loadFixtures()
        val steady = f.getJSONArray("physics_steady")
        for (i in 0 until steady.length()) {
            val row = steady.getJSONObject(i)
            val actual = CyclingPhysics.solveCyclingSpeedMps(
                powerWatts = row.getDouble("power"),
                gradePct = row.getDouble("grade"),
                totalMassKg = row.getDouble("mass"),
            )
            assertEquals("Steady mismatch at index $i", row.getDouble("speed_mps"), actual, 1e-4)
        }

        val steps = f.getJSONArray("physics_steps")
        var v = 0.0
        for (i in 0 until steps.length()) {
            val row = steps.getJSONObject(i)
            v = CyclingPhysics.stepCyclingSpeedMps(v, row.getDouble("power"), row.getDouble("grade"), row.getDouble("dt"), 93.5)
            assertEquals("Step mismatch at $i", row.getDouble("speed_mps"), v, 1e-4)
        }
    }

    @Test
    fun physiologyMatchesPythonExactly() {
        val arr = loadFixtures().getJSONArray("physiology")
        for (i in 0 until arr.length()) {
            val row = arr.getJSONObject(i)
            val hr = if (row.isNull("hr")) null else row.getInt("hr")
            when (row.getString("kind")) {
                "bike" -> {
                    val actual = Physiology.computeCyclingKcalPerSec(
                        row.getDouble("p"), hr, row.getDouble("w"), row.getDouble("h"), row.getInt("age"), row.getString("sex")
                    )
                    assertEquals("Bike kcal mismatch $i", row.getDouble("kcal_s"), actual, 1e-6)
                }
                "walk" -> {
                    val actualK = Physiology.estimateWalkKcalPerSec(
                        row.getDouble("spd"), row.getDouble("inc"), row.getDouble("w"), hr,
                        row.getDouble("h"), row.getBoolean("run"), row.getInt("age"), row.getString("sex")
                    )
                    assertEquals("Walk kcal mismatch $i", row.getDouble("kcal_s"), actualK, 1e-6)
                    assertEquals(row.getInt("watts"), Physiology.estimateTreadmillWatts(row.getDouble("spd"), row.getDouble("inc"), row.getDouble("w")))
                    assertEquals(row.getInt("cad"), Physiology.estimateWalkCadenceSpm(row.getDouble("spd"), row.getDouble("h"), row.getBoolean("run")))
                }
                "row" -> {
                    val split = if (row.isNull("split")) null else row.getDouble("split")
                    val w = Physiology.estimateRowingPowerWatts(split, row.getDouble("spm"), row.getInt("lvl"), 15)
                    assertEquals(row.getInt("watts"), w)
                    val k = Physiology.estimateRowingKcalPerSec(w, row.getDouble("spm"), row.getDouble("w"), hr, row.getDouble("h"), row.getInt("age"), row.getString("sex"))
                    assertEquals("Row kcal mismatch $i", row.getDouble("kcal_s"), k, 1e-6)
                }
            }
        }
    }

    @Test
    fun bleParsersAndDomyosFramingMatchPython() {
        val ble = loadFixtures().getJSONObject("ble")

        val bt = BikeTelemetry()
        FtmsParsers.parseFtmsIndoorBikeData(hexToBytes(ble.getString("bike_hex")), bt)
        val bExp = ble.getJSONObject("bike_expected")
        assertEquals(bExp.getDouble("speed_kmh"), bt.instSpeedKmh, 1e-4)
        assertEquals(bExp.getDouble("cadence_rpm"), bt.cadenceRpm, 1e-4)
        assertEquals(bExp.getInt("resistance"), bt.resistanceLevel)
        assertEquals(bExp.getInt("power"), bt.powerWatts)
        assertEquals(bExp.getInt("hr"), bt.bikeHrBpm)

        val wt = TreadmillTelemetry()
        FtmsParsers.parseFtmsTreadmillData(hexToBytes(ble.getString("walk_hex")), wt)
        val wExp = ble.getJSONObject("walk_expected")
        assertEquals(wExp.getDouble("speed_kmh"), wt.instSpeedKmh, 1e-4)
        assertEquals(wExp.getInt("distance_m"), wt.nativeDistanceM)
        assertEquals(wExp.getDouble("incline_pct"), wt.inclinePct!!, 1e-4)
        assertEquals(wExp.getInt("hr"), wt.treadmillHrBpm)

        val rt = RowerTelemetry()
        FtmsParsers.parseFtmsRowerData(hexToBytes(ble.getString("row_hex")), rt)
        val rExp = ble.getJSONObject("row_expected")
        assertEquals(rExp.getDouble("spm"), rt.strokeRateSpm, 1e-4)
        assertEquals(rExp.getInt("strokes"), rt.nativeStrokes)
        assertEquals(rExp.getInt("distance_m"), rt.nativeDistanceM)
        assertEquals(rExp.getDouble("pace_500m_s"), rt.instPace500mS!!, 1e-4)
        assertEquals(rExp.getInt("power"), rt.instPowerWatts)
        assertEquals(rExp.getInt("level"), rt.nativeLevel)

        val (hrBpm, rrMs) = FtmsParsers.parseHrMeasurement(hexToBytes(ble.getString("hr_hex")))
        val hExp = ble.getJSONObject("hr_expected")
        assertEquals(hExp.getInt("hr_bpm"), hrBpm)
        assertEquals(hExp.getInt("rr_ms"), rrMs)

        assertEquals(ble.getString("domyos_ad_21_hex"), bytesToHex(FtmsParsers.buildDomyos23ByteAdFrame(21)))

        val domParser = DomyosRxParser()
        // Feed garbage prefix + valid frame split across 2 BLE ATT chunks
        val rx = byteArrayOf(0x01, 0x02, 0xF0.toByte(), 0x00) + hexToBytes(ble.getString("domyos_rx_hex"))
        val f1 = domParser.feed(rx.copyOfRange(0, 15))
        val f2 = domParser.feed(rx.copyOfRange(15, rx.size))
        assertTrue(f1.isEmpty())
        assertEquals(1, f2.size)
        assertEquals(31.5, f2[0].speedKmh, 1e-4)
        assertEquals(84, f2[0].cadenceOrSpm)
        assertEquals(19, f2[0].level)
    }

    @Test
    fun fitEncoderAndReaderMatchPythonGoldenFiles() {
        val f = loadFixtures()
        assertEquals(f.getInt("fit_crc_hello"), FitEncoder.fitCrc16("hello world".toByteArray()))

        // Parse Python-generated FIT files with Kotlin reader
        val pyCyc = Base64.getDecoder().decode(f.getString("cycling_fit_b64"))
        val pyCycSum = FitEncoder.readFitSummary(pyCyc)
        assertEquals("bike", pyCycSum.mode)
        assertEquals("Golden Ride", pyCycSum.activityName)
        assertEquals(45.0, pyCycSum.distanceM, 0.2)
        assertEquals(5.0, pyCycSum.timerS, 0.1)
        assertEquals(230, pyCycSum.avgPower)
        assertEquals(142, pyCycSum.avgHr)

        val pyWalk = Base64.getDecoder().decode(f.getString("walk_fit_b64"))
        val pyWalkSum = FitEncoder.readFitSummary(pyWalk)
        assertEquals("walk", pyWalkSum.mode)
        assertEquals("Virtual Walk", pyWalkSum.activityName)
        assertEquals(7.0, pyWalkSum.distanceM, 0.2)

        // Encode in Kotlin and verify valid CRC + round-trip summary
        val ktCyc = FitEncoder.encodeCyclingFitBytes(
            CyclingSessionSummary(
                startUnixTs = 1796400000.0,
                endUnixTs = 1796400005.0,
                totalElapsedS = 5.0,
                totalTimerS = 5.0,
                totalDistanceM = 45.0,
                totalCaloriesKcal = 2,
                totalAscentM = 1.5,
                totalDescentM = 0.0,
                totalWorkJoules = 1100,
                ftpWatts = 230,
                activityName = "Golden Ride",
                samples = (0 until 5).map { i ->
                    CyclingRecordSample(
                        1796400000.0 + i, i.toDouble(), 32.4, i * 9.0,
                        46.253 + i * 0.0001, 20.1414, 80.0 + i * 0.3, 1.5,
                        140 + i, 85, 220 + i * 5, 18, i
                    )
                },
            )
        )
        assertEquals(pyCyc.size, ktCyc.size)
        // Verify trailing FIT CRC-16
        val computedCrc = FitEncoder.fitCrc16(ktCyc.copyOfRange(0, ktCyc.size - 2))
        val storedCrc = (ktCyc[ktCyc.size - 2].toInt() and 0xFF) or ((ktCyc[ktCyc.size - 1].toInt() and 0xFF) shl 8)
        assertEquals(computedCrc, storedCrc)

        val ktCycSum = FitEncoder.readFitSummary(ktCyc)
        assertEquals("Golden Ride", ktCycSum.activityName)
        assertEquals(45.0, ktCycSum.distanceM, 0.2)

        val ktWalk = FitEncoder.encodeWalkFitBytes(
            WalkSessionSummary(
                startUnixTs = 1796400000.0,
                endUnixTs = 1796400005.0,
                totalElapsedS = 5.0,
                totalTimerS = 5.0,
                totalDistanceM = 7.0,
                totalCaloriesKcal = 1,
                totalAscentM = 0.2,
                totalDescentM = 0.0,
                totalSteps = 10,
                totalWorkJoules = 420,
                activityName = "Virtual Walk",
                samples = (0 until 5).map { i ->
                    WalkRecordSample(1796400000.0 + i, i.toDouble(), 5.0, i * 1.4, 2.0, 80.0 + i * 0.04, 96 + i, 118, 84, null, 1, i * 2)
                },
            )
        )
        assertEquals(pyWalk.size, ktWalk.size)
        val walkCrc = FitEncoder.fitCrc16(ktWalk.copyOfRange(0, ktWalk.size - 2))
        val walkStored = (ktWalk[ktWalk.size - 2].toInt() and 0xFF) or ((ktWalk[ktWalk.size - 1].toInt() and 0xFF) shl 8)
        assertEquals(walkCrc, walkStored)
    }

    @Test
    fun nativeCounterTrackerAndRouteGeometryWorkCorrectly() {
        val tr = NativeCounterTracker(30.0, 5.0)
        tr.reset(100)
        var tot = 0.0
        tot = tr.update(tot, 0.3, 100, 1000.0, true)
        assertFalse(tr.active)
        tot = tr.update(tot, 0.3, 101, 1000.2, true)
        assertTrue(tr.active)
        assertEquals(1.3, tot, 1e-6)
        tot = tr.update(tot, 0.3, 102, 1001.0, true)
        assertEquals(2.3, tot, 1e-6)
        // Reset counter never steps backward
        tot = tr.update(tot, 0.3, 0, 1001.5, true)
        assertTrue(tot > 2.3)

        val demo = RouteGeometry.generateOfflineDemoRoute()
        assertTrue(demo.isLoop)
        assertTrue(demo.totalDistanceM > 6000.0)
        val openP2p = RouteGeometry.buildRouteModel(listOf(Triple(46.25, 20.14, 80.0), Triple(46.27, 20.14, 120.0)), "Open")
        assertFalse(openP2p.isLoop)

        // Resistance downhill 0.6x damping & 0% difficulty
        val s0 = RiderSettings(difficultyPct = 0.0, baseLevel = 18)
        assertEquals(18.0, CyclingPhysics.desiredResistanceLevel(-10.0, s0).second, 1e-6)
        val s50 = RiderSettings(difficultyPct = 50.0, baseLevel = 18, gradeSensitivity = 1.0)
        // -10% * 0.5 = -5% effective -> * 0.6 = -3 -> 15.0
        assertEquals(15.0, CyclingPhysics.desiredResistanceLevel(-10.0, s50).second, 1e-6)
    }

    @Test
    fun structuredWorkoutMatchesPythonExactly() {
        val fixtures = loadFixtures().getJSONArray("structured_workouts")
        val settings = RiderSettings(
            weightKg = 85.0, heightCm = 188.0, age = 32, sex = "male",
            ftpWatts = 230, baseLevel = 18, minLevel = 1, maxLevel = 32,
        )
        for (i in 0 until fixtures.length()) {
            val row = fixtures.getJSONObject(i)
            val exp = row.getJSONObject("expected")
            val tKcal = if (row.isNull("target_kcal")) null else row.getInt("target_kcal")
            val actual = StructuredWorkoutGenerator.generate(
                row.getInt("duration_min"),
                row.getString("intensity"),
                tKcal,
                settings,
            )
            assertEquals("Name mismatch $i", exp.getString("name"), actual.name)
            assertEquals("Duration mismatch $i", exp.getInt("duration_s"), actual.durationS)
            assertEquals("Duration sum mismatch $i", actual.durationS, actual.steps.sumOf { it.durationS })
            assertEquals("Est kcal mismatch $i", exp.getInt("est_kcal"), actual.estKcal)
            assertEquals("Avg watts mismatch $i", exp.getInt("avg_target_watts"), actual.avgTargetWatts)
            assertEquals("TSS mismatch $i", exp.getDouble("est_tss"), actual.estTss, 0.2)
            assertEquals("Note mismatch $i", exp.getString("note"), actual.note)
            val expSteps = exp.getJSONArray("steps")
            assertEquals("Step count mismatch $i", expSteps.length(), actual.steps.size)
            for (j in 0 until expSteps.length()) {
                val es = expSteps.getJSONObject(j)
                val ac = actual.steps[j]
                assertEquals("Step $i/$j name", es.getString("name"), ac.name)
                assertEquals("Step $i/$j dur", es.getInt("duration_s"), ac.durationS)
                assertEquals("Step $i/$j watts", es.getInt("target_watts"), ac.targetWatts)
                assertEquals("Step $i/$j level", es.getInt("target_level"), ac.targetLevel)
            }
        }
    }

    @Test
    fun rowingWorkoutMatchesPythonExactly() {
        val fixtures = loadFixtures().getJSONArray("rowing_workouts")
        val settings = RiderSettings(
            weightKg = 85.0, heightCm = 188.0, age = 32, sex = "male",
            rowBaseLevel = 1,
        )
        for (i in 0 until fixtures.length()) {
            val row = fixtures.getJSONObject(i)
            val exp = row.getJSONObject("expected")
            val tKcal = if (row.isNull("target_kcal")) null else row.getInt("target_kcal")
            val actual = StructuredWorkoutGenerator.generateRowing(
                row.getInt("duration_min"),
                row.getString("intensity"),
                tKcal,
                settings,
            )
            assertEquals("Row name $i", exp.getString("name"), actual.name)
            assertEquals("Row dur $i", exp.getInt("duration_s"), actual.durationS)
            assertEquals("Row dur sum $i", actual.durationS, actual.steps.sumOf { it.durationS })
            assertEquals("Row kcal $i", exp.getInt("est_kcal"), actual.estKcal)
            assertEquals("Row avgW $i", exp.getInt("avg_target_watts"), actual.avgTargetWatts)
            assertEquals("Row TSS $i", exp.getDouble("est_tss"), actual.estTss, 0.2)
            assertEquals("Row note $i", exp.getString("note"), actual.note)
            val expSteps = exp.getJSONArray("steps")
            assertEquals("Row steps $i", expSteps.length(), actual.steps.size)
            for (j in 0 until expSteps.length()) {
                val es = expSteps.getJSONObject(j)
                val ac = actual.steps[j]
                assertEquals("Row step $i/$j name", es.getString("name"), ac.name)
                assertEquals("Row step $i/$j dur", es.getInt("duration_s"), ac.durationS)
                assertEquals("Row step $i/$j watts", es.getInt("target_watts"), ac.targetWatts)
                assertEquals("Row step $i/$j spm", es.getInt("target_cadence_rpm"), ac.targetCadenceRpm)
                assertEquals("Row step $i/$j level", es.getInt("target_level"), ac.targetLevel)
                assertEquals("Row step $i/$j split", es.getDouble("target_split_500m_s"), ac.targetSplit500mS ?: -1.0, 0.2)
            }
        }
    }

    @Test
    fun playfulWorkoutStylesMatchPythonExactly() {
        val fixtures = loadFixtures().getJSONArray("playful_workouts")
        val bikeSettings = RiderSettings(
            weightKg = 85.0, heightCm = 188.0, age = 32, sex = "male",
            ftpWatts = 230, baseLevel = 18, minLevel = 1, maxLevel = 32,
        )
        val rowSettings = RiderSettings(
            weightKg = 85.0, heightCm = 188.0, age = 32, sex = "male",
            rowBaseLevel = 1,
        )
        for (i in 0 until fixtures.length()) {
            val row = fixtures.getJSONObject(i)
            val exp = row.getJSONObject("expected")
            val kind = row.getString("kind")
            val style = row.getString("style")
            val tKcal = if (row.isNull("target_kcal")) null else row.getInt("target_kcal")
            val actual = if (kind == "bike") {
                StructuredWorkoutGenerator.generate(row.getInt("duration_min"), row.getString("intensity"), tKcal, bikeSettings, style)
            } else {
                StructuredWorkoutGenerator.generateRowing(row.getInt("duration_min"), row.getString("intensity"), tKcal, rowSettings, style)
            }
            assertEquals("Playful name $i", exp.getString("name"), actual.name)
            assertEquals("Playful dur $i", exp.getInt("duration_s"), actual.durationS)
            assertEquals("Playful dur sum $i", actual.durationS, actual.steps.sumOf { it.durationS })
            assertEquals("Playful kcal $i", exp.getInt("est_kcal"), actual.estKcal)
            assertEquals("Playful avgW $i", exp.getInt("avg_target_watts"), actual.avgTargetWatts)
            val expSteps = exp.getJSONArray("steps")
            assertEquals("Playful steps $i", expSteps.length(), actual.steps.size)
            for (j in 0 until expSteps.length()) {
                val es = expSteps.getJSONObject(j)
                val ac = actual.steps[j]
                assertEquals("Playful $i/$j name", es.getString("name"), ac.name)
                assertEquals("Playful $i/$j dur", es.getInt("duration_s"), ac.durationS)
                assertEquals("Playful $i/$j watts", es.getInt("target_watts"), ac.targetWatts)
                assertEquals("Playful $i/$j level", es.getInt("target_level"), ac.targetLevel)
            }
        }
    }
}

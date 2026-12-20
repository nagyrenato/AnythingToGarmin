package com.anythingtogarmin.app

import com.anythingtogarmin.app.ble.BikeTelemetry
import com.anythingtogarmin.app.ble.DomyosRxParser
import com.anythingtogarmin.app.ble.EllipticalTelemetry
import com.anythingtogarmin.app.ble.FtmsParsers
import com.anythingtogarmin.app.ble.RowerTelemetry
import com.anythingtogarmin.app.ble.TreadmillTelemetry
import com.anythingtogarmin.app.domain.CyclingPhysics
import com.anythingtogarmin.app.domain.NativeCounterTracker
import com.anythingtogarmin.app.domain.Physiology
import com.anythingtogarmin.app.domain.RiderSettings
import com.anythingtogarmin.app.fit.CyclingRecordSample
import com.anythingtogarmin.app.fit.CyclingSessionSummary
import com.anythingtogarmin.app.fit.FitConstants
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
    fun ellipticalParityMatchesPythonExactly() {
        val f = loadFixtures()
        val ble = f.getJSONObject("ble")
        val et = EllipticalTelemetry()
        FtmsParsers.parseFtmsCrossTrainerData(hexToBytes(ble.getString("cross_trainer_hex")), et)
        val exp = ble.getJSONObject("cross_trainer_expected")
        assertEquals(exp.getDouble("speed_kmh"), et.instSpeedKmh, 1e-4)
        assertEquals(exp.getInt("distance_m"), et.nativeDistanceM)
        assertEquals(exp.getDouble("cadence_spm"), et.cadenceSpm, 1e-4)
        assertEquals(exp.getDouble("strides"), et.nativeStrides!!, 1e-4)
        assertEquals(exp.getDouble("incline_pct"), et.inclinePct!!, 1e-4)
        assertEquals(exp.getInt("level"), et.nativeLevel)
        assertEquals(exp.getInt("power"), et.instPowerWatts)
        assertEquals(exp.getInt("hr"), et.ellipticalHrBpm)

        val phys = f.getJSONArray("elliptical_physiology")
        for (i in 0 until phys.length()) {
            val row = phys.getJSONObject(i)
            val hr = if (row.isNull("hr")) null else row.getInt("hr")
            val w = Physiology.estimateEllipticalWatts(
                row.getDouble("spm"), row.getDouble("spd"), row.getInt("lvl"), 16, row.getDouble("inc"), row.getDouble("w")
            )
            assertEquals("Elliptical watts mismatch $i", row.getInt("watts"), w)
            val k = Physiology.estimateEllipticalKcalPerSec(
                w, row.getDouble("spm"), row.getDouble("spd"), row.getDouble("w"),
                hr, row.getDouble("h"), row.getInt("age"), row.getString("sex")
            )
            assertEquals("Elliptical kcal mismatch $i", row.getDouble("kcal_s"), k, 1e-6)
        }

        val pyFit = Base64.getDecoder().decode(f.getString("elliptical_fit_b64"))
        val pySum = FitEncoder.readFitSummary(pyFit)
        assertEquals("elliptical", pySum.mode)
        assertEquals("Elliptical", pySum.sportLabel)
        assertEquals(FitConstants.SPORT_FITNESS_EQUIPMENT, pySum.sport)
        assertEquals(FitConstants.SUB_SPORT_ELLIPTICAL, pySum.subSport)

        val ktFit = FitEncoder.encodeWalkFitBytes(
            WalkSessionSummary(
                startUnixTs = 1796400000.0, endUnixTs = 1796400005.0,
                totalElapsedS = 5.0, totalTimerS = 5.0, totalDistanceM = 11.4,
                totalCaloriesKcal = 2, totalAscentM = 0.3, totalDescentM = 0.0,
                totalSteps = 10, totalWorkJoules = 740, activityName = "Elliptical",
                sport = FitConstants.SPORT_FITNESS_EQUIPMENT, subSport = FitConstants.SUB_SPORT_ELLIPTICAL,
                samples = (0 until 5).map { i ->
                    WalkRecordSample(1796400000.0 + i, i.toDouble(), 8.2, i * 2.28, 3.0, 80.0 + i * 0.06, 136 + i, 126, 148, 9, i, i * 2)
                },
            )
        )
        assertEquals(pyFit.size, ktFit.size)
        val crc = FitEncoder.fitCrc16(ktFit.copyOfRange(0, ktFit.size - 2))
        val stored = (ktFit[ktFit.size - 2].toInt() and 0xFF) or ((ktFit[ktFit.size - 1].toInt() and 0xFF) shl 8)
        assertEquals(crc, stored)
        val ktSum = FitEncoder.readFitSummary(ktFit)
        assertEquals("elliptical", ktSum.mode)
        assertEquals("Elliptical", ktSum.activityName)
    }
}

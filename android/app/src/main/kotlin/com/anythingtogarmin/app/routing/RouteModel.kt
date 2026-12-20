package com.anythingtogarmin.app.routing

import com.anythingtogarmin.app.domain.CyclingPhysics
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import org.xmlpull.v1.XmlPullParser
import org.xmlpull.v1.XmlPullParserFactory
import java.io.File
import java.io.StringReader
import java.net.URLEncoder
import java.util.concurrent.TimeUnit
import kotlin.math.PI
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

data class RoutePoint(
    val distM: Double,
    val lat: Double,
    val lon: Double,
    val elevM: Double,
    val bearingDeg: Double = 0.0,
    val gradePct: Double = 0.0,
)

data class RouteSample(
    val lat: Double,
    val lon: Double,
    val elevM: Double,
    val bearingDeg: Double,
    val gradePct: Double,
)

data class GeocodeResult(val name: String, val lat: Double, val lon: Double)

data class SavedRouteItem(
    val filename: String,
    val name: String,
    val distanceKm: Double,
    val ascentM: Int,
)

data class RiderPowerProfile(
    val flatPowerW: Int = 196,
    val avgPowerW: Int = 196,
    val climbBoostPerPct: Double = 0.025,
    val maxClimbBoost: Double = 0.28,
    val sampleRides: Int = 0,
    val source: String = "ftp",
)

data class RouteModel(
    val name: String,
    val points: List<RoutePoint>,
    val totalDistanceM: Double,
    val totalAscentM: Double,
    val totalDescentM: Double,
    val minElevM: Double,
    val maxElevM: Double,
    val mode: String = "p2p",
) {
    private val dists: DoubleArray = DoubleArray(points.size) { points[it].distM }

    val isLoop: Boolean
        get() = points.size >= 2 &&
            RouteGeometry.haversineMeters(points.first().lat, points.first().lon, points.last().lat, points.last().lon) <= 250.0

    fun sampleAtDistance(distM: Double): RouteSample {
        if (points.isEmpty()) return RouteSample(0.0, 0.0, 0.0, 0.0, 0.0)
        if (distM <= 0.0 || points.size == 1) {
            val p = points.first()
            return RouteSample(p.lat, p.lon, p.elevM, p.bearingDeg, p.gradePct)
        }
        if (distM >= totalDistanceM) {
            val p = points.last()
            return RouteSample(p.lat, p.lon, p.elevM, p.bearingDeg, p.gradePct)
        }
        var lo = 0
        var hi = points.size - 1
        while (lo + 1 < hi) {
            val mid = (lo + hi) ushr 1
            if (dists[mid] <= distM) lo = mid else hi = mid
        }
        val p0 = points[lo]
        val p1 = points[lo + 1]
        val seg = p1.distM - p0.distM
        val t = if (seg > 1e-6) (distM - p0.distM) / seg else 0.0
        val diff = ((p1.bearingDeg - p0.bearingDeg + 540.0) % 360.0) - 180.0
        return RouteSample(
            lat = p0.lat + (p1.lat - p0.lat) * t,
            lon = p0.lon + (p1.lon - p0.lon) * t,
            elevM = p0.elevM + (p1.elevM - p0.elevM) * t,
            bearingDeg = (p0.bearingDeg + diff * t + 360.0) % 360.0,
            gradePct = p0.gradePct + (p1.gradePct - p0.gradePct) * t,
        )
    }

    fun estimateTimeSec(
        fromDistM: Double = 0.0,
        basePowerW: Double,
        totalMassKg: Double,
        climbBoostPerPct: Double = 0.025,
        maxClimbBoost: Double = 0.28,
    ): Double {
        if (points.size < 2) return 0.0
        val step = max(1, points.size / 400)
        var totalSec = 0.0
        var i = 0
        while (i < points.size - 1) {
            val next = min(points.size - 1, i + step)
            val d0 = points[i].distM
            val d1 = points[next].distM
            if (d1 > fromDistM) {
                val ds = d1 - max(d0, fromDistM)
                if (ds > 0.0) {
                    val g = 0.5 * (points[i].gradePct + points[next].gradePct)
                    val boost = if (climbBoostPerPct > 0.0) {
                        min(maxClimbBoost, max(0.0, g - 1.5) * climbBoostPerPct)
                    } else 0.0
                    val v = CyclingPhysics.solveCyclingSpeedMps(basePowerW * (1.0 + boost), g, totalMassKg)
                    totalSec += ds / v
                }
            }
            i = next
        }
        return totalSec
    }

    fun toJson(): JSONObject {
        val coords = JSONArray()
        for (p in points) {
            coords.put(JSONArray().put(p.lon).put(p.lat).put(p.elevM))
        }
        return JSONObject()
            .put("name", name)
            .put("mode", mode)
            .put("total_distance_m", totalDistanceM)
            .put("total_ascent_m", totalAscentM)
            .put("total_descent_m", totalDescentM)
            .put("min_elev_m", minElevM)
            .put("max_elev_m", maxElevM)
            .put("coordinates", coords)
    }

    companion object {
        fun fromJson(obj: JSONObject): RouteModel {
            val coordsArr = obj.getJSONArray("coordinates")
            val raw = ArrayList<Triple<Double, Double, Double>>(coordsArr.length())
            for (i in 0 until coordsArr.length()) {
                val c = coordsArr.getJSONArray(i)
                raw.add(Triple(c.getDouble(1), c.getDouble(0), c.optDouble(2, 0.0)))
            }
            return RouteGeometry.buildRouteModel(
                raw,
                name = obj.optString("name", "Saved Route"),
                mode = obj.optString("mode", "saved")
            )
        }
    }
}

object RouteGeometry {
    private const val EARTH_R = 6371000.0

    fun haversineMeters(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val p1 = Math.toRadians(lat1)
        val p2 = Math.toRadians(lat2)
        val dp = Math.toRadians(lat2 - lat1)
        val dl = Math.toRadians(lon2 - lon1)
        val a = sin(dp / 2.0) * sin(dp / 2.0) + cos(p1) * cos(p2) * sin(dl / 2.0) * sin(dl / 2.0)
        return 2.0 * EARTH_R * atan2(sqrt(a), sqrt(max(0.0, 1.0 - a)))
    }

    fun initialBearingDeg(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val p1 = Math.toRadians(lat1)
        val p2 = Math.toRadians(lat2)
        val dl = Math.toRadians(lon2 - lon1)
        val x = sin(dl) * cos(p2)
        val y = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl)
        return (Math.toDegrees(atan2(x, y)) + 360.0) % 360.0
    }

    fun offsetLatLon(lat: Double, lon: Double, distM: Double, bearingDeg: Double): Pair<Double, Double> {
        val ang = distM / EARTH_R
        val brg = Math.toRadians(bearingDeg)
        val p1 = Math.toRadians(lat)
        val l1 = Math.toRadians(lon)
        val p2 = asin(sin(p1) * cos(ang) + cos(p1) * sin(ang) * cos(brg))
        val l2 = l1 + atan2(sin(brg) * sin(ang) * cos(p1), cos(ang) - sin(p1) * sin(p2))
        return Math.toDegrees(p2) to Math.toDegrees(l2)
    }

    private fun bisectLeft(arr: DoubleArray, target: Double): Int {
        var lo = 0; var hi = arr.size
        while (lo < hi) {
            val mid = (lo + hi) ushr 1
            if (arr[mid] < target) lo = mid + 1 else hi = mid
        }
        return lo
    }

    private fun bisectRight(arr: DoubleArray, target: Double): Int {
        var lo = 0; var hi = arr.size
        while (lo < hi) {
            val mid = (lo + hi) ushr 1
            if (arr[mid] <= target) lo = mid + 1 else hi = mid
        }
        return lo
    }

    fun buildRouteModel(
        rawCoords: List<Triple<Double, Double, Double>>,
        name: String,
        mode: String = "p2p",
    ): RouteModel {
        require(rawCoords.size >= 2) { "Route needs at least 2 points" }
        val clean = ArrayList<DoubleArray>(rawCoords.size)
        var cumD = 0.0
        var prevLat = rawCoords[0].first
        var prevLon = rawCoords[0].second
        clean.add(doubleArrayOf(0.0, prevLat, prevLon, rawCoords[0].third))
        for (i in 1 until rawCoords.size) {
            val (lat, lon, elev) = rawCoords[i]
            val d = haversineMeters(prevLat, prevLon, lat, lon)
            if (d < 0.5) continue
            cumD += d
            clean.add(doubleArrayOf(cumD, lat, lon, elev))
            prevLat = lat; prevLon = lon
        }
        require(clean.size >= 2) { "Route has zero length" }

        val n = clean.size
        val dists = DoubleArray(n) { clean[it][0] }
        val rawElevs = DoubleArray(n) { clean[it][3] }
        val smoothElevs = DoubleArray(n)
        for (i in 0 until n) {
            val lo = bisectLeft(dists, dists[i] - 40.0)
            val hi = bisectRight(dists, dists[i] + 40.0)
            var sum = 0.0
            for (k in lo until hi) sum += rawElevs[k]
            smoothElevs[i] = if (hi > lo) sum / (hi - lo) else rawElevs[i]
        }

        val points = ArrayList<RoutePoint>(n)
        var totalAsc = 0.0
        var totalDesc = 0.0
        for (i in 0 until n) {
            val elevI = smoothElevs[i]
            if (i > 0) {
                val de = elevI - smoothElevs[i - 1]
                if (de > 0) totalAsc += de else totalDesc += -de
            }
            val brg = if (i < n - 1) {
                initialBearingDeg(clean[i][1], clean[i][2], clean[i + 1][1], clean[i + 1][2])
            } else {
                points.lastOrNull()?.bearingDeg ?: 0.0
            }
            var iBack = max(0, bisectLeft(dists, dists[i] - 45.0))
            var iFwd = min(n - 1, bisectRight(dists, dists[i] + 45.0) - 1)
            if (iFwd <= iBack) {
                iBack = max(0, i - 1); iFwd = min(n - 1, i + 1)
            }
            val dd = dists[iFwd] - dists[iBack]
            val grade = if (dd > 1.0) {
                (((smoothElevs[iFwd] - smoothElevs[iBack]) / dd) * 100.0).coerceIn(-18.0, 22.0)
            } else 0.0

            points.add(RoutePoint(dists[i], clean[i][1], clean[i][2], elevI, brg, grade))
        }

        return RouteModel(
            name = name,
            points = points,
            totalDistanceM = dists.last(),
            totalAscentM = totalAsc,
            totalDescentM = totalDesc,
            minElevM = smoothElevs.min(),
            maxElevM = smoothElevs.max(),
            mode = mode,
        )
    }

    fun generateOfflineDemoRoute(
        centerLat: Double = 46.2530,
        centerLon: Double = 20.1414,
        targetKm: Double = 8.0,
    ): RouteModel {
        val numPts = 240
        val radiusM = (targetKm * 1000.0) / (2.0 * PI)
        val raw = ArrayList<Triple<Double, Double, Double>>(numPts + 1)
        for (i in 0..numPts) {
            val theta = (i.toDouble() / numPts) * 2.0 * PI
            val rMod = radiusM * (1.0 + 0.18 * sin(2.0 * theta) + 0.08 * cos(3.0 * theta))
            val (lat, lon) = offsetLatLon(centerLat, centerLon, rMod, Math.toDegrees(theta))
            val elev = 80.0 + 55.0 * (0.5 - 0.5 * cos(theta)) + 24.0 * sin(2.0 * theta) + 12.0 * sin(5.0 * theta)
            raw.add(Triple(lat, lon, elev))
        }
        return buildRouteModel(raw, "Szeged Demo Loop (${"%.1f".format(targetKm)} km)", "demo")
    }
}

class RouteRepository(
    private val routesDir: File,
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .build(),
) {
    private val ua = "AnythingToGarmin-Android/1.0"

    private fun fetchJson(url: String): String {
        val req = Request.Builder().url(url).header("User-Agent", ua).build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw RuntimeException("HTTP ${resp.code}")
            return resp.body?.string() ?: throw RuntimeException("Empty body")
        }
    }

    fun fetchElevationsOpenMeteo(latlons: List<Pair<Double, Double>>): List<Double> {
        val elevs = ArrayList<Double>(latlons.size)
        for (i in latlons.indices step 90) {
            val chunk = latlons.subList(i, min(latlons.size, i + 90))
            val lats = chunk.joinToString(",") { "%.5f".format(it.first) }
            val lons = chunk.joinToString(",") { "%.5f".format(it.second) }
            val json = JSONObject(fetchJson("https://api.open-meteo.com/v1/elevation?latitude=$lats&longitude=$lons"))
            val arr = json.getJSONArray("elevation")
            for (k in 0 until arr.length()) elevs.add(arr.getDouble(k))
        }
        return elevs
    }

    fun routeViaBrouter(waypoints: List<Pair<Double, Double>>, profile: String = "fastbike"): List<Triple<Double, Double, Double>> {
        val lonlats = waypoints.joinToString("|") { "%.6f,%.6f".format(it.second, it.first) }
        val url = "https://brouter.de/brouter?lonlats=${URLEncoder.encode(lonlats, "UTF-8")}&profile=$profile&alternativeidx=0&format=geojson"
        val data = JSONObject(fetchJson(url))
        val coords = data.getJSONArray("features").getJSONObject(0).getJSONObject("geometry").getJSONArray("coordinates")
        val out = ArrayList<Triple<Double, Double, Double>>(coords.length())
        for (i in 0 until coords.length()) {
            val c = coords.getJSONArray(i)
            out.add(Triple(c.getDouble(1), c.getDouble(0), if (c.length() >= 3 && !c.isNull(2)) c.getDouble(2) else 0.0))
        }
        return out
    }

    fun routeViaOsrm(waypoints: List<Pair<Double, Double>>): List<Triple<Double, Double, Double>> {
        val coordsStr = waypoints.joinToString(";") { "%.6f,%.6f".format(it.second, it.first) }
        val data = JSONObject(fetchJson("https://router.project-osrm.org/route/v1/cycling/$coordsStr?overview=full&geometries=geojson"))
        val raw = data.getJSONArray("routes").getJSONObject(0).getJSONObject("geometry").getJSONArray("coordinates")
        val latlons = (0 until raw.length()).map { raw.getJSONArray(it).let { c -> c.getDouble(1) to c.getDouble(0) } }
        val elevs = enrichElevations(latlons)
        return latlons.indices.map { Triple(latlons[it].first, latlons[it].second, elevs[it]) }
    }

    private fun enrichElevations(latlons: List<Pair<Double, Double>>): List<Double> {
        if (latlons.size <= 250) return fetchElevationsOpenMeteo(latlons)
        val step = latlons.size / 220.0
        val idxSet = sortedSetOf<Int>()
        for (i in 0 until 220) idxSet.add((i * step).roundToInt().coerceIn(0, latlons.size - 1))
        idxSet.add(latlons.size - 1)
        val sampleIdx = idxSet.toList()
        val sampleElevs = fetchElevationsOpenMeteo(sampleIdx.map { latlons[it] })
        val out = ArrayList<Double>(latlons.size)
        var ptr = 0
        for (i in latlons.indices) {
            while (ptr + 1 < sampleIdx.size && sampleIdx[ptr + 1] < i) ptr++
            val i0 = sampleIdx[ptr]
            val i1 = sampleIdx[min(ptr + 1, sampleIdx.size - 1)]
            val e = if (i1 == i0) sampleElevs[ptr] else {
                val t = (i - i0).toDouble() / (i1 - i0)
                sampleElevs[ptr] + (sampleElevs[min(ptr + 1, sampleElevs.size - 1)] - sampleElevs[ptr]) * t
            }
            out.add(e)
        }
        return out
    }

    fun fetchCyclingRoute(waypoints: List<Pair<Double, Double>>, profile: String = "fastbike"): List<Triple<Double, Double, Double>> {
        val errors = mutableListOf<String>()
        try { return routeViaBrouter(waypoints, profile) } catch (e: Exception) { errors.add("BRouter: ${e.message}") }
        try { return routeViaOsrm(waypoints) } catch (e: Exception) { errors.add("OSRM: ${e.message}") }
        throw RuntimeException("Routing failed (${errors.joinToString("; ")})")
    }

    fun generateRouteByDistance(
        startLat: Double,
        startLon: Double,
        targetKm: Double,
        style: String = "loop",
        seed: Long? = null,
    ): RouteModel {
        val clampedKm = targetKm.coerceIn(1.0, 200.0)
        val targetM = clampedKm * 1000.0
        val rng = Random(seed ?: System.currentTimeMillis())
        val baseBearing = rng.nextDouble(0.0, 360.0)
        val cw = if (rng.nextBoolean()) 1.0 else -1.0

        fun buildWps(radiusM: Double): List<Pair<Double, Double>> {
            if (style == "out_and_back") {
                val mid = RouteGeometry.offsetLatLon(startLat, startLon, radiusM, baseBearing)
                return listOf(startLat to startLon, mid, startLat to startLon)
            }
            val (cLat, cLon) = RouteGeometry.offsetLatLon(startLat, startLon, radiusM, baseBearing)
            val back = (baseBearing + 180.0) % 360.0
            val w1 = RouteGeometry.offsetLatLon(cLat, cLon, radiusM, (back + cw * 95.0 + 360.0) % 360.0)
            val w2 = RouteGeometry.offsetLatLon(cLat, cLon, radiusM, (back + cw * 180.0 + 360.0) % 360.0)
            val w3 = RouteGeometry.offsetLatLon(cLat, cLon, radiusM, (back + cw * 265.0 + 360.0) % 360.0)
            return listOf(startLat to startLon, w1, w2, w3, startLat to startLon)
        }

        var radiusM = if (style == "out_and_back") (targetM / 2.0) / 1.28 else targetM / (2.0 * PI * 1.28)
        var best: RouteModel? = null
        var bestErr = Double.POSITIVE_INFINITY
        for (attempt in 0 until 2) {
            val raw = fetchCyclingRoute(buildWps(radiusM))
            val label = "${"%.1f".format(clampedKm)} km ${if (style == "out_and_back") "Out & Back" else "Loop"}"
            val model = RouteGeometry.buildRouteModel(raw, label, "distance")
            val err = kotlin.math.abs(model.totalDistanceM - targetM) / targetM
            if (err < bestErr) { bestErr = err; best = model }
            if (err <= 0.12 || attempt == 1) break
            radiusM *= (targetM / max(100.0, model.totalDistanceM)).coerceIn(0.45, 2.0)
        }
        val finalModel = best!!
        val actualKm = finalModel.totalDistanceM / 1000.0
        return finalModel.copy(name = "${"%.1f".format(actualKm)} km ${if (style == "out_and_back") "Out & Back" else "Loop"}")
    }

    fun geocodeNominatim(query: String): List<GeocodeResult> {
        val url = "https://nominatim.openstreetmap.org/search?q=${URLEncoder.encode(query, "UTF-8")}&format=json&limit=5"
        val arr = JSONArray(fetchJson(url))
        return (0 until arr.length()).map {
            val o = arr.getJSONObject(it)
            GeocodeResult(o.optString("display_name", query), o.getDouble("lat"), o.getDouble("lon"))
        }
    }

    fun parseGpxToRoute(gpxText: String, fallbackName: String = "Imported GPX"): RouteModel {
        val factory = XmlPullParserFactory.newInstance().apply { isNamespaceAware = true }
        val parser = factory.newPullParser()
        parser.setInput(StringReader(gpxText.trim()))

        var routeName = fallbackName
        val trkPts = mutableListOf<Triple<Double, Double, Double?>>()
        val rtePts = mutableListOf<Triple<Double, Double, Double?>>()
        var curLat: Double? = null; var curLon: Double? = null; var curEle: Double? = null
        var inPtTag: String? = null
        var textBuf = ""
        var ev = parser.eventType
        while (ev != XmlPullParser.END_DOCUMENT) {
            when (ev) {
                XmlPullParser.START_TAG -> {
                    val tag = parser.name.lowercase()
                    textBuf = ""
                    if (tag == "trkpt" || tag == "rtept") {
                        inPtTag = tag
                        curLat = parser.getAttributeValue(null, "lat")?.toDoubleOrNull()
                        curLon = parser.getAttributeValue(null, "lon")?.toDoubleOrNull()
                        curEle = null
                    }
                }
                XmlPullParser.TEXT -> textBuf += parser.text
                XmlPullParser.END_TAG -> {
                    val tag = parser.name.lowercase()
                    if (tag == "name" && routeName == fallbackName && textBuf.isNotBlank()) {
                        routeName = textBuf.trim()
                    } else if (tag == "ele" && inPtTag != null) {
                        curEle = textBuf.trim().toDoubleOrNull()
                    } else if (tag == inPtTag) {
                        if (curLat != null && curLon != null) {
                            val pt = Triple(curLat, curLon, curEle)
                            if (tag == "trkpt") trkPts.add(pt) else rtePts.add(pt)
                        }
                        inPtTag = null
                    }
                }
            }
            ev = parser.next()
        }
        val chosen = if (trkPts.size >= 2) trkPts else rtePts
        require(chosen.size >= 2) { "GPX file contains fewer than 2 points" }
        val hasElev = chosen.any { it.third != null }
        val coords3d: List<Triple<Double, Double, Double>> = if (hasElev) {
            var lastE = chosen.first { it.third != null }.third!!
            chosen.map { (lat, lon, ele) ->
                val e = ele ?: lastE; lastE = e; Triple(lat, lon, e)
            }
        } else {
            try {
                val elevs = enrichElevations(chosen.map { it.first to it.second })
                chosen.indices.map { Triple(chosen[it].first, chosen[it].second, elevs[it]) }
            } catch (_: Exception) {
                chosen.map { Triple(it.first, it.second, 0.0) }
            }
        }
        return RouteGeometry.buildRouteModel(coords3d, routeName, "gpx")
    }

    fun listSavedRoutes(): List<SavedRouteItem> {
        routesDir.mkdirs()
        return routesDir.listFiles { f -> f.isFile && f.name.endsWith(".json") }
            ?.sortedBy { it.name }
            ?.mapNotNull { file ->
                runCatching {
                    val o = JSONObject(file.readText())
                    SavedRouteItem(
                        filename = file.name,
                        name = o.optString("name", file.name),
                        distanceKm = (o.optDouble("total_distance_m", 0.0) / 1000.0),
                        ascentM = o.optDouble("total_ascent_m", 0.0).roundToInt(),
                    )
                }.getOrNull()
            } ?: emptyList()
    }

    fun saveRoute(route: RouteModel, customName: String? = null): String {
        routesDir.mkdirs()
        val named = if (!customName.isNullOrBlank()) route.copy(name = customName.trim().take(60)) else route
        val safe = named.name.map { if (it.isLetterOrDigit() || it == '-' || it == '_') it else '_' }.joinToString("").take(40).ifBlank { "route" }
        val fn = "${safe}_${System.currentTimeMillis() / 1000}.json"
        File(routesDir, fn).writeText(named.toJson().toString())
        return fn
    }

    fun loadSavedRoute(filename: String): RouteModel {
        val file = File(routesDir, File(filename).name)
        require(file.isFile) { "Route file not found" }
        return RouteModel.fromJson(JSONObject(file.readText()))
    }

    fun deleteSavedRoute(filename: String): Boolean {
        val file = File(routesDir, File(filename).name)
        return file.isFile && file.delete()
    }
}

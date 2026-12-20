package com.anythingtogarmin.app.ui

import android.graphics.Color as AndroidColor
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.anythingtogarmin.app.domain.RideState
import com.anythingtogarmin.app.routing.RouteModel
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraPosition
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.Property
import org.maplibre.android.style.layers.PropertyFactory
import org.maplibre.android.style.sources.GeoJsonSource
import org.json.JSONArray
import org.json.JSONObject

enum class CameraMode(val label: String) {
    FOLLOW_2D("2D Follow"),
    FREE("Free Map");

    fun next(): CameraMode = entries[(ordinal + 1) % entries.size]
}

fun gradeHexColor(g: Double): String = when {
    g >= 8.0 -> "#ef4444"
    g >= 5.0 -> "#f97316"
    g >= 2.0 -> "#f59e0b"
    g <= -2.0 -> "#38bdf8"
    else -> "#22c55e"
}

private fun buildRouteGeoJson(route: RouteModel?): String {
    val features = JSONArray()
    if (route != null && route.points.size >= 2) {
        var curColor: String? = null
        var curLine = JSONArray()
        for (i in 0 until route.points.size - 1) {
            val p0 = route.points[i]
            val p1 = route.points[i + 1]
            val col = gradeHexColor(p0.gradePct)
            if (col != curColor) {
                if (curLine.length() >= 2 && curColor != null) {
                    features.put(lineFeature(curColor, curLine))
                }
                curColor = col
                curLine = JSONArray()
                curLine.put(JSONArray().put(p0.lon).put(p0.lat))
                curLine.put(JSONArray().put(p1.lon).put(p1.lat))
            } else {
                curLine.put(JSONArray().put(p1.lon).put(p1.lat))
            }
        }
        if (curLine.length() >= 2 && curColor != null) {
            features.put(lineFeature(curColor, curLine))
        }
    }
    return JSONObject().put("type", "FeatureCollection").put("features", features).toString()
}

private fun lineFeature(color: String, coords: JSONArray): JSONObject =
    JSONObject()
        .put("type", "Feature")
        .put("properties", JSONObject().put("color", color))
        .put("geometry", JSONObject().put("type", "LineString").put("coordinates", coords))

private fun buildWaypointsGeoJson(waypoints: List<Pair<Double, Double>>): String {
    val features = JSONArray()
    waypoints.forEachIndexed { idx, (lat, lon) ->
        val col = when {
            idx == 0 -> "#22c55e"
            idx == waypoints.lastIndex && waypoints.size >= 2 -> "#ef4444"
            else -> "#38bdf8"
        }
        features.put(
            JSONObject()
                .put("type", "Feature")
                .put("properties", JSONObject().put("color", col))
                .put("geometry", JSONObject().put("type", "Point").put("coordinates", JSONArray().put(lon).put(lat)))
        )
    }
    return JSONObject().put("type", "FeatureCollection").put("features", features).toString()
}

private fun buildRiderGeoJson(lat: Double, lon: Double, glowHex: String): String {
    val feat = JSONObject()
        .put("type", "Feature")
        .put("properties", JSONObject().put("color", glowHex))
        .put("geometry", JSONObject().put("type", "Point").put("coordinates", JSONArray().put(lon).put(lat)))
    return JSONObject().put("type", "FeatureCollection").put("features", JSONArray().put(feat)).toString()
}

@Composable
fun BikeMapView(
    modifier: Modifier = Modifier,
    route: RouteModel?,
    lat: Double,
    lon: Double,
    bearingDeg: Double,
    rideState: RideState,
    cameraMode: CameraMode,
    riderGlowHex: String,
    waypoints: List<Pair<Double, Double>>,
    flyToTarget: Pair<Double, Double>?,
    onMapTap: (Double, Double) -> Unit,
    onMapCenterChanged: (Double, Double) -> Unit,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val currentOnTap by rememberUpdatedState(onMapTap)
    val currentOnCenter by rememberUpdatedState(onMapCenterChanged)

    remember { MapLibre.getInstance(context) }
    val mapView = remember { MapView(context).apply { onCreate(null) } }
    var mapRef by remember { mutableStateOf<MapLibreMap?>(null) }
    var styleReady by remember { mutableStateOf(false) }
    var lastFittedRouteName by remember { mutableStateOf<String?>(null) }

    DisposableEffect(lifecycleOwner, mapView) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> mapView.onStart()
                Lifecycle.Event.ON_RESUME -> mapView.onResume()
                Lifecycle.Event.ON_PAUSE -> mapView.onPause()
                Lifecycle.Event.ON_STOP -> mapView.onStop()
                Lifecycle.Event.ON_DESTROY -> mapView.onDestroy()
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            mapView.onPause()
            mapView.onStop()
            mapView.onDestroy()
        }
    }

    // Update route polyline + fit bounds on new route
    LaunchedEffect(route, styleReady) {
        val m = mapRef ?: return@LaunchedEffect
        val st = m.style ?: return@LaunchedEffect
        if (!styleReady) return@LaunchedEffect
        (st.getSource("route-segments") as? GeoJsonSource)?.setGeoJson(buildRouteGeoJson(route))
        if (route != null && route.points.size >= 2 && route.name != lastFittedRouteName && rideState != RideState.RIDING) {
            lastFittedRouteName = route.name
            val b = LatLngBounds.Builder()
            for (p in route.points) b.include(LatLng(p.lat, p.lon))
            runCatching { m.animateCamera(CameraUpdateFactory.newLatLngBounds(b.build(), 120), 450) }
        }
    }

    // Update waypoint pins
    LaunchedEffect(waypoints, styleReady) {
        val st = mapRef?.style ?: return@LaunchedEffect
        if (!styleReady) return@LaunchedEffect
        (st.getSource("route-waypoints") as? GeoJsonSource)?.setGeoJson(buildWaypointsGeoJson(waypoints))
    }

    // Fly to geocoded search result
    LaunchedEffect(flyToTarget, styleReady) {
        val m = mapRef ?: return@LaunchedEffect
        val target = flyToTarget ?: return@LaunchedEffect
        if (!styleReady) return@LaunchedEffect
        m.animateCamera(
            CameraUpdateFactory.newCameraPosition(
                CameraPosition.Builder().target(LatLng(target.first, target.second)).zoom(13.5).tilt(0.0).bearing(0.0).build()
            ),
            600
        )
    }

    // Update rider marker & 2D follow camera at 5 Hz
    LaunchedEffect(lat, lon, bearingDeg, rideState, cameraMode, riderGlowHex, styleReady) {
        val m = mapRef ?: return@LaunchedEffect
        val st = m.style ?: return@LaunchedEffect
        if (!styleReady) return@LaunchedEffect
        (st.getSource("rider-pos") as? GeoJsonSource)?.setGeoJson(buildRiderGeoJson(lat, lon, riderGlowHex))

        if (rideState == RideState.RIDING && cameraMode == CameraMode.FOLLOW_2D) {
            val curZoom = m.cameraPosition.zoom
            val targetZoom = if (curZoom in 12.0..18.5) curZoom else 15.5
            val cam = CameraPosition.Builder()
                .target(LatLng(lat, lon))
                .bearing(0.0)
                .tilt(0.0)
                .zoom(targetZoom)
                .build()
            m.animateCamera(CameraUpdateFactory.newCameraPosition(cam), 220)
        }
    }

    AndroidView(
        modifier = modifier,
        factory = {
            mapView.getMapAsync { m ->
                mapRef = m
                m.uiSettings.isCompassEnabled = false
                m.uiSettings.isLogoEnabled = false
                m.uiSettings.isAttributionEnabled = false
                m.uiSettings.isTiltGesturesEnabled = false
                m.uiSettings.isRotateGesturesEnabled = false
                m.cameraPosition = CameraPosition.Builder()
                    .target(LatLng(lat, lon))
                    .zoom(13.5)
                    .tilt(0.0)
                    .bearing(0.0)
                    .build()

                m.addOnMapClickListener { point ->
                    currentOnTap(point.latitude, point.longitude)
                    false
                }
                m.addOnCameraIdleListener {
                    val t = m.cameraPosition.target
                    if (t != null) currentOnCenter(t.latitude, t.longitude)
                }

                m.setStyle(Style.Builder().fromUri("https://tiles.openfreemap.org/styles/liberty")) { st ->
                    st.addSource(GeoJsonSource("route-segments", buildRouteGeoJson(route)))
                    st.addLayer(
                        LineLayer("route-casing", "route-segments").withProperties(
                            PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                            PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                            PropertyFactory.lineColor(AndroidColor.parseColor("#0b0f17")),
                            PropertyFactory.lineWidth(12f),
                            PropertyFactory.lineOpacity(0.65f),
                        )
                    )
                    st.addLayer(
                        LineLayer("route-line", "route-segments").withProperties(
                            PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                            PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                            PropertyFactory.lineColor(Expression.get("color")),
                            PropertyFactory.lineWidth(6.5f),
                            PropertyFactory.lineOpacity(0.92f),
                        )
                    )
                    st.addSource(GeoJsonSource("route-waypoints", buildWaypointsGeoJson(waypoints)))
                    st.addLayer(
                        CircleLayer("route-waypoints-layer", "route-waypoints").withProperties(
                            PropertyFactory.circleRadius(8f),
                            PropertyFactory.circleColor(Expression.get("color")),
                            PropertyFactory.circleStrokeWidth(2f),
                            PropertyFactory.circleStrokeColor(AndroidColor.WHITE),
                        )
                    )
                    st.addSource(GeoJsonSource("rider-pos", buildRiderGeoJson(lat, lon, riderGlowHex)))
                    st.addLayer(
                        CircleLayer("rider-glow", "rider-pos").withProperties(
                            PropertyFactory.circleRadius(14f),
                            PropertyFactory.circleColor(Expression.get("color")),
                            PropertyFactory.circleOpacity(0.32f),
                        )
                    )
                    st.addLayer(
                        CircleLayer("rider-dot", "rider-pos").withProperties(
                            PropertyFactory.circleRadius(7f),
                            PropertyFactory.circleColor(AndroidColor.parseColor("#0ea5e9")),
                            PropertyFactory.circleStrokeWidth(2.5f),
                            PropertyFactory.circleStrokeColor(AndroidColor.WHITE),
                        )
                    )
                    styleReady = true
                }
            }
            mapView
        },
    )
}

package com.anythingtogarmin.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.anythingtogarmin.app.domain.CyclingPhysics
import com.anythingtogarmin.app.domain.StructuredWorkout
import com.anythingtogarmin.app.domain.RideState
import com.anythingtogarmin.app.domain.RiderSettings
import com.anythingtogarmin.app.routing.RiderPowerProfile
import com.anythingtogarmin.app.routing.RouteModel
import com.anythingtogarmin.app.service.ChartPoint
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

fun gradeComposeColor(g: Double): Color = when {
    g >= 8.0 -> Color(0xFFEF4444)
    g >= 5.0 -> Color(0xFFF97316)
    g >= 2.0 -> Color(0xFFF59E0B)
    g <= -2.0 -> Color(0xFF38BDF8)
    else -> Color(0xFF22C55E)
}

fun formatTime(secIn: Double): String {
    val sec = max(0, secIn.toInt())
    val h = sec / 3600
    val m = (sec % 3600) / 60
    val s = sec % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%02d:%02d".format(m, s)
}

fun formatEstDuration(secIn: Double): String {
    val sec = max(0, secIn.roundToInt())
    val h = sec / 3600
    val m = (sec % 3600) / 60
    return if (h > 0) "${h}h ${"%02d".format(m)}m" else "${max(1, m)}m"
}

@Composable
fun ElevationProfileStrip(
    route: RouteModel?,
    currentDistM: Double,
    elevNowM: Double,
    settings: RiderSettings,
    riderProfile: RiderPowerProfile,
    rideState: RideState,
    timerS: Double,
    avgPowerW: Int,
    modifier: Modifier = Modifier,
) {
    Box(modifier = modifier.clip(RoundedCornerShape(6.dp))) {
        if (route != null && route.points.size >= 2) {
            val pts = route.points
            val totalD = max(1.0, route.totalDistanceM)
            val minE = route.minElevM - 10.0
            val maxE = max(minE + 30.0, route.maxElevM + 10.0)
            val step = max(1, pts.size / 220)

            Canvas(modifier = Modifier.fillMaxSize()) {
                val w = size.width
                val h = size.height
                var i = 0
                while (i < pts.size - 1) {
                    val j = min(pts.size - 1, i + step)
                    val x0 = ((pts[i].distM / totalD) * w).toFloat()
                    val x1 = ((pts[j].distM / totalD) * w).toFloat()
                    val y0 = (h - ((pts[i].elevM - minE) / (maxE - minE)) * (h - 14f) - 2f).toFloat()
                    val y1 = (h - ((pts[j].elevM - minE) / (maxE - minE)) * (h - 14f) - 2f).toFloat()
                    val col = gradeComposeColor(pts[i].gradePct)
                    val fillPath = Path().apply {
                        moveTo(x0, h); lineTo(x0, y0); lineTo(x1, y1); lineTo(x1, h); close()
                    }
                    drawPath(fillPath, col.copy(alpha = 0.35f))
                    drawLine(col, Offset(x0, y0), Offset(x1, y1), strokeWidth = 3f)
                    i = j
                }
                val cx = ((currentDistM / totalD).coerceIn(0.0, 1.0) * w).toFloat()
                val cx500 = (((currentDistM + 500.0) / totalD).coerceIn(0.0, 1.0) * w).toFloat()
                if (cx500 > cx + 1f) {
                    drawRect(Color.White.copy(alpha = 0.14f), Offset(cx, 0f), Size(cx500 - cx, h))
                }
                drawLine(Color.White, Offset(cx, 0f), Offset(cx, h), strokeWidth = 3f)
            }

            // Adaptive live ETA
            var baseW = if (riderProfile.flatPowerW >= 50) riderProfile.flatPowerW.toDouble() else max(50.0, settings.ftpWatts * 0.85)
            if (rideState == RideState.RIDING && timerS >= 60.0 && avgPowerW >= 40) {
                val liveWt = min(0.75, ((timerS - 60.0) / 540.0) * 0.75)
                baseW = baseW * (1.0 - liveWt) + avgPowerW * liveWt
            }
            val remEta = route.estimateTimeSec(
                fromDistM = currentDistM,
                basePowerW = baseW,
                totalMassKg = settings.weightKg + settings.bikeWeightKg,
                climbBoostPerPct = riderProfile.climbBoostPerPct,
                maxClimbBoost = riderProfile.maxClimbBoost,
            )
            val remKm = max(0.0, (totalD - currentDistM) / 1000.0)
            Text(
                text = "${elevNowM.roundToInt()} m • ↑${route.totalAscentM.roundToInt()} m • ${"%.1f".format(remKm)} km left (~${formatEstDuration(remEta)})",
                color = Color(0xFFCBD5E1),
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
            )
        } else {
            Text(
                text = "Elevation — Load or build a route",
                color = Color(0xFF94A3B8),
                fontSize = 11.sp,
                modifier = Modifier.align(Alignment.CenterStart).padding(start = 6.dp),
            )
        }
    }
}

@Composable
fun UpcomingSlopeRadar(
    route: RouteModel?,
    currentDistM: Double,
    curGradePct: Double,
    curTargetLevel: Int,
    settings: RiderSettings,
    manualOffset: Int,
    modifier: Modifier = Modifier,
) {
    val steps = listOf(100, 200, 300, 400, 500)
    var headText = "Next 500m —"
    var headColor = Color(0xFF94A3B8)
    val bars = mutableListOf<Triple<Int, Double, Int>>()

    if (route != null && route.points.size >= 2) {
        var firstChange: Triple<Int, Double, Int>? = null
        for (off in steps) {
            val g = route.sampleAtDistance(currentDistM + off).gradePct
            val (_, desired) = CyclingPhysics.desiredResistanceLevel(g, settings, manualOffset)
            val lvl = desired.roundToInt().coerceIn(settings.minLevel, settings.maxLevel)
            bars.add(Triple(off, g, lvl))
            if (firstChange == null && (abs(lvl - curTargetLevel) >= 1 || abs(g - curGradePct) >= 1.5)) {
                firstChange = Triple(off, g, lvl)
            }
        }
        if (firstChange != null) {
            val (off, g, lvl) = firstChange
            val up = lvl > curTargetLevel || (lvl == curTargetLevel && g > curGradePct)
            headText = "${if (up) "↗" else "↘"} ${if (g >= 0) "+" else ""}${"%.1f".format(g)}% in ${off}m → L$lvl"
            headColor = gradeComposeColor(g)
        } else {
            val gAvg = route.sampleAtDistance(currentDistM + 200.0).gradePct
            headText = "→ Steady (${if (gAvg >= 0) "+" else ""}${"%.1f".format(gAvg)}%)"
        }
    }

    Column(
        modifier = modifier
            .clip(RoundedCornerShape(8.dp))
            .background(Color.White.copy(alpha = 0.05f))
            .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(8.dp))
            .padding(horizontal = 7.dp, vertical = 4.dp),
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = headText,
            color = headColor,
            fontSize = 10.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Row(
            modifier = Modifier.fillMaxWidth().height(26.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp),
            verticalAlignment = Alignment.Bottom,
        ) {
            val displayBars = bars.ifEmpty { steps.map { Triple(it, 0.0, curTargetLevel) } }
            for ((_, g, _) in displayBars) {
                val barH = (9.0 + g * 1.1).roundToInt().coerceIn(4, 16)
                val col = if (route != null) gradeComposeColor(g) else Color(0xFF334155)
                Column(
                    modifier = Modifier.weight(1f).fillMaxHeight(),
                    verticalArrangement = Arrangement.Bottom,
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(barH.dp)
                            .clip(RoundedCornerShape(3.dp))
                            .background(col)
                    )
                    Text(
                        text = "${if (g >= 0) "+" else ""}${g.roundToInt()}%",
                        color = if (abs(g) >= 2.0 && route != null) col else Color(0xFF94A3B8),
                        fontSize = 8.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                    )
                }
            }
        }
    }
}

@Composable
fun LiveSessionChartCard(
    points: List<ChartPoint>,
    isWalk: Boolean,
    maxHrBpm: Int,
    windowSec: Int,
    onWindowChange: (Int) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(Color(0xC8111827))
            .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(12.dp))
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                LegendChip("HR (bpm)", Color(0xFFEF4444))
                if (isWalk) {
                    LegendChip("Speed (km/h)", Color(0xFF38BDF8))
                    LegendChip("Incline (%)", Color(0xFF22C55E))
                } else {
                    LegendChip("Power (W)", Color(0xFFF59E0B))
                    LegendChip("Split /500m", Color(0xFF38BDF8))
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                for ((sec, lbl) in listOf(300 to "5m", 600 to "10m", 0 to "All")) {
                    val active = windowSec == sec
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(if (active) Color(0x3838BDF8) else Color.White.copy(alpha = 0.05f))
                            .border(1.dp, if (active) Color(0xFF38BDF8) else Color.White.copy(alpha = 0.11f), RoundedCornerShape(6.dp))
                            .clickable { onWindowChange(sec) }
                            .padding(horizontal = 8.dp, vertical = 2.dp)
                    ) {
                        Text(lbl, color = if (active) Color.White else Color(0xFF94A3B8), fontSize = 10.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }

        val visible = if (windowSec > 0 && points.isNotEmpty()) {
            val minT = points.last().t - windowSec
            points.filter { it.t >= minT }
        } else points

        Box(modifier = Modifier.fillMaxWidth().weight(1f, fill = true)) {
            if (visible.size < 2) {
                Text(
                    "Live session graph appears once workout starts...",
                    color = Color(0xFF64748B),
                    fontSize = 12.sp,
                    modifier = Modifier.align(Alignment.Center),
                )
            } else {
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val w = size.width
                    val h = size.height
                    for (i in 1..3) {
                        val gy = h * i / 4f
                        drawLine(Color.White.copy(alpha = 0.06f), Offset(0f, gy), Offset(w, gy), 1f)
                    }
                    val t0 = visible.first().t
                    val t1 = max(t0 + 1.0, visible.last().t)
                    val padT = 8f
                    val padB = 8f
                    val plotH = max(10f, h - padT - padB)
                    fun xOf(t: Double) = (((t - t0) / (t1 - t0)) * (w - 8f) + 4f).toFloat()

                    fun drawSeries(getter: (ChartPoint) -> Double?, minV: Double, maxV: Double, color: Color, invert: Boolean = false) {
                        val span = max(0.001, maxV - minV)
                        val path = Path()
                        var started = false
                        for (p in visible) {
                            val v = getter(p)
                            if (v == null || !v.isFinite()) { started = false; continue }
                            val norm = ((v - minV) / span).coerceIn(0.0, 1.0)
                            val y = (padT + (if (invert) norm else 1.0 - norm) * plotH).toFloat()
                            val x = xOf(p.t)
                            if (!started) { path.moveTo(x, y); started = true } else path.lineTo(x, y)
                        }
                        if (started) {
                            drawPath(path, color, style = Stroke(width = 3.5f, cap = StrokeCap.Round, join = StrokeJoin.Round))
                        }
                    }

                    if (isWalk) {
                        val maxSpd = max(8.0, visible.maxOf { it.spd }) * 1.1
                        val maxInc = max(10.0, visible.maxOf { it.inc })
                        drawSeries({ it.inc }, 0.0, maxInc, Color(0xFF22C55E))
                        drawSeries({ it.spd }, 0.0, maxSpd, Color(0xFF38BDF8))
                        drawSeries({ it.hr?.toDouble() }, 55.0, maxHrBpm.toDouble(), Color(0xFFEF4444))
                    } else {
                        val maxPwr = max(250.0, visible.maxOf { it.pwr.toDouble() }) * 1.1
                        val splits = visible.mapNotNull { it.split }.filter { it in 60.0..360.0 }
                        val minSpl = if (splits.isNotEmpty()) max(75.0, splits.min() - 10.0) else 95.0
                        val maxSpl = if (splits.isNotEmpty()) min(260.0, splits.max() + 15.0) else 185.0
                        drawSeries({ it.pwr.toDouble() }, 0.0, maxPwr, Color(0xFFF59E0B))
                        drawSeries({ it.split?.takeIf { s -> s in 60.0..360.0 } }, minSpl, maxSpl, Color(0xFF38BDF8), invert = true)
                        drawSeries({ it.hr?.toDouble() }, 60.0, maxHrBpm.toDouble(), Color(0xFFEF4444))
                    }
                }
            }
        }
    }
}

@Composable
fun WorkoutProfileChartCard(
    workout: StructuredWorkout?,
    elapsedS: Double,
    ftpWatts: Int,
    modifier: Modifier = Modifier,
) {
    fun zoneColor(watts: Int): Color {
        if (ftpWatts <= 0) return Color(0xFF38BDF8)
        val pct = (watts.toDouble() / ftpWatts) * 100.0
        return when {
            pct < 55 -> Color(0xFF94A3B8)
            pct <= 75 -> Color(0xFF38BDF8)
            pct <= 90 -> Color(0xFF22C55E)
            pct <= 105 -> Color(0xFFF59E0B)
            pct <= 120 -> Color(0xFFF97316)
            else -> Color(0xFFEF4444)
        }
    }
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(Color(0xC8111827))
            .border(1.dp, Color.White.copy(alpha = 0.11f), RoundedCornerShape(12.dp))
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (workout != null) {
                Text(
                    "${workout.name} · Avg ${workout.avgTargetWatts}W · ~${workout.estKcal} kcal · TSS ${workout.estTss.roundToInt()}",
                    color = Color.White,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                val pct = ((elapsedS / max(1, workout.durationS)) * 100.0).roundToInt().coerceIn(0, 100)
                Text("$pct%", color = Color(0xFF94A3B8), fontSize = 11.sp, fontFamily = FontFamily.Monospace)
            } else {
                Text("Structured Workout", color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
            }
        }
        Box(modifier = Modifier.fillMaxWidth().weight(1f, fill = true)) {
            if (workout == null || workout.steps.isEmpty()) {
                Text(
                    "Open Setup → Workout to generate a routine",
                    color = Color(0xFF64748B),
                    fontSize = 12.sp,
                    modifier = Modifier.align(Alignment.Center),
                )
            } else {
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val w = size.width
                    val h = size.height
                    val totalS = max(1, workout.durationS).toDouble()
                    val maxPct = max(1.15, workout.steps.maxOf { it.targetPctFtp }) * 1.1
                    val padT = 8f
                    val padB = 6f
                    val plotH = max(10f, h - padT - padB)
                    var acc = 0.0
                    for (st in workout.steps) {
                        val x0 = ((acc / totalS) * (w - 8f) + 4f).toFloat()
                        val bw = max(2f, ((st.durationS / totalS) * (w - 8f)).toFloat() - 2f)
                        val bh = max(8f, ((st.targetPctFtp / maxPct) * plotH).toFloat())
                        val y0 = padT + plotH - bh
                        val col = zoneColor(st.targetWatts)
                        val done = elapsedS >= acc + st.durationS
                        val active = elapsedS >= acc && elapsedS < acc + st.durationS
                        drawRect(
                            color = col.copy(alpha = if (active) 0.95f else if (done) 0.35f else 0.65f),
                            topLeft = Offset(x0, y0),
                            size = Size(bw, bh),
                        )
                        if (active) {
                            drawRect(
                                color = Color.White,
                                topLeft = Offset(x0, y0),
                                size = Size(bw, bh),
                                style = Stroke(width = 3f),
                            )
                        }
                        acc += st.durationS
                    }
                    // FTP dashed line
                    val ftpY = (padT + plotH - (1.0 / maxPct) * plotH).toFloat()
                    drawLine(
                        color = Color.White.copy(alpha = 0.30f),
                        start = Offset(4f, ftpY),
                        end = Offset(w - 4f, ftpY),
                        strokeWidth = 2f,
                        pathEffect = PathEffect.dashPathEffect(floatArrayOf(8f, 8f)),
                    )
                    // Playhead
                    val px = ((elapsedS.coerceIn(0.0, totalS) / totalS) * (w - 8f) + 4f).toFloat()
                    drawLine(
                        color = Color.White,
                        start = Offset(px, 2f),
                        end = Offset(px, padT + plotH),
                        strokeWidth = 4f,
                    )
                }
            }
        }
    }
}

@Composable
private fun LegendChip(label: String, color: Color) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Box(modifier = Modifier.width(10.dp).height(3.dp).background(color, RoundedCornerShape(2.dp)))
        Text(label, color = Color(0xFF94A3B8), fontSize = 10.sp)
    }
}

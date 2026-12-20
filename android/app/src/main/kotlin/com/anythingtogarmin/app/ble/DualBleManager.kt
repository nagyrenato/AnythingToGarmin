package com.anythingtogarmin.app.ble

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import com.anythingtogarmin.app.domain.ActivityMode
import com.anythingtogarmin.app.domain.RiderSettings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

data class DiscoveredBleDevice(
    val address: String,
    val name: String,
    val rssi: Int? = null,
    val serviceUuids: Set<UUID> = emptySet(),
    val connected: Boolean = false,
    val preferred: Boolean = false,
) {
    val isEquipmentCandidate: Boolean
        get() {
            if (serviceUuids.any {
                    it == BleUuids.FTMS_SERVICE || it == BleUuids.CPS_SERVICE ||
                        it == BleUuids.DOMYOS_ISSC_SERVICE || it == BleUuids.DOMYOS_FFF0_SERVICE
                }
            ) return true
            val up = name.uppercase()
            return (BleUuids.BIKE_NAME_HINTS + BleUuids.TREADMILL_NAME_HINTS + BleUuids.ROWER_NAME_HINTS + BleUuids.ELLIPTICAL_NAME_HINTS).any { it in up }
        }

    val isHrCandidate: Boolean
        get() {
            if (BleUuids.HRS_SERVICE in serviceUuids) return true
            val up = name.uppercase()
            return BleUuids.HR_NAME_HINTS.any { it in up }
        }

    val isVenuMatch: Boolean
        get() {
            val up = name.uppercase()
            return "VENU" in up || "GARMIN" in up
        }
}

/**
 * Serializes Android BluetoothGatt operations (characteristic writes, descriptor
 * writes, reads) so Android never silently drops overlapping GATT calls.
 */
private class GattOpQueue(private val scope: CoroutineScope) {
    private val queue = ConcurrentLinkedQueue<() -> Unit>()
    private val busy = AtomicBoolean(false)
    private var timeoutJob: Job? = null

    fun enqueue(op: () -> Unit) {
        queue.add(op)
        drain()
    }

    fun onOpComplete() {
        timeoutJob?.cancel()
        busy.set(false)
        drain()
    }

    fun clear() {
        timeoutJob?.cancel()
        queue.clear()
        busy.set(false)
    }

    private fun drain() {
        if (!busy.compareAndSet(false, true)) return
        val next = queue.poll()
        if (next == null) {
            busy.set(false)
            return
        }
        timeoutJob?.cancel()
        timeoutJob = scope.launch {
            delay(1800L)
            busy.set(false)
            drain()
        }
        try {
            next()
        } catch (_: Exception) {
            onOpComplete()
        }
    }
}

@SuppressLint("MissingPermission")
class DualBleManager(
    private val context: Context,
    private val getMode: () -> ActivityMode,
    private val getSettings: () -> RiderSettings,
    private val onHrUpdate: (bpm: Int, rrMs: Int?) -> Unit,
    private val onHrBattery: (pct: Int) -> Unit,
    private val onEquipmentReady: () -> Unit,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val btManager = context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private val adapter: BluetoothAdapter? get() = btManager?.adapter

    val bikeTel = BikeTelemetry()
    val walkTel = TreadmillTelemetry()
    val rowTel = RowerTelemetry()
    val ellipticalTel = EllipticalTelemetry()
    private val domyosRx = DomyosRxParser()

    private val rawDevices = ConcurrentHashMap<String, BluetoothDevice>()
    private val discovered = ConcurrentHashMap<String, DiscoveredBleDevice>()

    private val _equipmentConnected = MutableStateFlow(false)
    val equipmentConnected: StateFlow<Boolean> = _equipmentConnected.asStateFlow()
    private val _equipmentName = MutableStateFlow("Not Connected")
    val equipmentName: StateFlow<String> = _equipmentName.asStateFlow()
    private val _equipmentStatus = MutableStateFlow("Scanning for Equipment...")
    val equipmentStatus: StateFlow<String> = _equipmentStatus.asStateFlow()

    private val _hrConnected = MutableStateFlow(false)
    val hrConnected: StateFlow<Boolean> = _hrConnected.asStateFlow()
    private val _hrName = MutableStateFlow("Not Connected")
    val hrName: StateFlow<String> = _hrName.asStateFlow()
    private val _hrStatus = MutableStateFlow("Scanning for Garmin Watch...")
    val hrStatus: StateFlow<String> = _hrStatus.asStateFlow()

    private var eqGatt: BluetoothGatt? = null
    private var eqAddress: String? = null
    private var eqConnecting = false
    @Volatile var eqGattReady = false
        private set
    private var ftmsCpChar: BluetoothGattCharacteristic? = null
    private var propWriteChar: BluetoothGattCharacteristic? = null
    private val eqQueue = GattOpQueue(scope)

    private var hrGatt: BluetoothGatt? = null
    private var hrAddress: String? = null
    private var hrConnecting = false
    @Volatile var hrGattReady = false
        private set
    private val hrQueue = GattOpQueue(scope)

    @Volatile var lastSentLevel: Int = -1
        private set
    @Volatile private var lastSentGrade: Double = -999.0
    @Volatile private var lastWriteTs: Double = 0.0
    private val writeMutex = Mutex()

    private var scanning = false
    private var keepaliveJob: Job? = null
    private var autoConnectJob: Job? = null

    fun start() {
        startScan()
        if (keepaliveJob == null) {
            keepaliveJob = scope.launch {
                while (isActive) {
                    delay(300L)
                    if (eqGattReady && propWriteChar != null) {
                        writeDomyosFrame(BleUuids.DOMYOS_NOOP_FRAME)
                    }
                }
            }
        }
        if (autoConnectJob == null) {
            autoConnectJob = scope.launch {
                while (isActive) {
                    delay(2500L)
                    autoConnectIfNeeded()
                }
            }
        }
    }

    fun stop() {
        stopScan()
        keepaliveJob?.cancel(); keepaliveJob = null
        autoConnectJob?.cancel(); autoConnectJob = null
        disconnectEquipment(restartScan = false)
        disconnectHr()
        scope.cancel()
    }

    fun startScan() {
        val scanner = adapter?.bluetoothLeScanner ?: run {
            _equipmentStatus.value = "Bluetooth unavailable / off"
            return
        }
        if (scanning) return
        try {
            val settings = ScanSettings.Builder()
                .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
                .build()
            scanner.startScan(null, settings, scanCallback)
            scanning = true
        } catch (e: SecurityException) {
            _equipmentStatus.value = "Grant Bluetooth permission"
        } catch (e: Exception) {
            _equipmentStatus.value = "BLE scan error: ${e.message?.take(40)}"
        }
    }

    fun stopScan() {
        if (!scanning) return
        try {
            adapter?.bluetoothLeScanner?.stopScan(scanCallback)
        } catch (_: Exception) {
        }
        scanning = false
    }

    fun triggerScan() {
        stopScan()
        startScan()
    }

    fun listDevices(): Pair<List<DiscoveredBleDevice>, List<DiscoveredBleDevice>> {
        val settings = getSettings()
        val prefEq = settings.preferredEquipmentFor(getMode()).trim().uppercase()
        val prefHr = settings.preferredHr.trim().uppercase()
        val sorted = discovered.values.sortedByDescending { it.rssi ?: -120 }
        val eqs = mutableListOf<DiscoveredBleDevice>()
        val hrs = mutableListOf<DiscoveredBleDevice>()
        for (d in sorted) {
            val up = d.name.uppercase()
            val addrUp = d.address.uppercase()
            val isPrefEq = prefEq.isNotEmpty() && (prefEq == addrUp || prefEq in up)
            val isPrefHr = prefHr.isNotEmpty() && (prefHr == addrUp || prefHr in up)
            val isEqConn = d.address == eqAddress && _equipmentConnected.value
            val isHrConn = d.address == hrAddress && _hrConnected.value
            if (d.isEquipmentCandidate || d.address == eqAddress || isPrefEq) {
                eqs.add(d.copy(connected = isEqConn, preferred = isPrefEq))
            }
            if (d.isHrCandidate || d.address == hrAddress || isPrefHr) {
                hrs.add(d.copy(connected = isHrConn, preferred = isPrefHr))
            }
        }
        return eqs to hrs
    }

    fun getDeviceIdentifier(address: String): String? {
        val d = discovered[address] ?: return address
        return if (d.name.isNotBlank() && !d.name.startsWith("BLE (")) d.name.trim() else d.address
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val dev = result.device ?: return
            val addr = dev.address ?: return
            rawDevices[addr] = dev
            val rawName = try { dev.name } catch (_: SecurityException) { null }
                ?: result.scanRecord?.deviceName
                ?: ""
            val cleanName = rawName.trim().ifBlank { "BLE ($addr)" }
            val uuids = result.scanRecord?.serviceUuids?.map { it.uuid }?.toSet() ?: emptySet()
            val prev = discovered[addr]
            discovered[addr] = DiscoveredBleDevice(
                address = addr,
                name = if (prev != null && cleanName.startsWith("BLE (") && !prev.name.startsWith("BLE (")) prev.name else cleanName,
                rssi = result.rssi,
                serviceUuids = (prev?.serviceUuids ?: emptySet()) + uuids,
            )
        }
    }

    private fun autoConnectIfNeeded() {
        val mode = getMode()
        val settings = getSettings()
        if (eqAddress == null && !eqConnecting) {
            val pref = settings.preferredEquipmentFor(mode).trim().uppercase()
            var best: DiscoveredBleDevice? = null
            if (pref.isNotEmpty()) {
                best = discovered.values.firstOrNull { d ->
                    d.address != hrAddress && !d.isVenuMatch &&
                        (pref == d.address.uppercase() || pref in d.name.uppercase())
                }
            }
            if (best == null) {
                for (d in discovered.values) {
                    if (d.address == hrAddress || d.isVenuMatch) continue
                    val up = d.name.uppercase()
                    when (mode) {
                        ActivityMode.BIKE -> {
                            if ("ROW" in up || "TREADMILL" in up || "WALK" in up) continue
                            if (BleUuids.BIKE_NAME_HINTS.any { it in up } || BleUuids.FTMS_SERVICE in d.serviceUuids) {
                                best = d
                                if ("BIKE" in up || "DOMYOS" in up) break
                            }
                        }
                        ActivityMode.WALK -> {
                            if ("BIKE" in up || "ROW" in up) continue
                            if (BleUuids.TREADMILL_NAME_HINTS.any { it in up }) {
                                best = d
                                if ("TREADMILL" in up || "WALK" in up || "PAD" in up) break
                            }
                        }
                        ActivityMode.ROW -> {
                            if ("BIKE" in up || "TREADMILL" in up || "WALK" in up) continue
                            if (BleUuids.ROWER_NAME_HINTS.any { it in up }) {
                                best = d
                                if ("ROW" in up || "DOMYOS" in up) break
                            }
                        }
                        ActivityMode.ELLIPTICAL -> {
                            if ("BIKE" in up || "TREADMILL" in up || "WALK" in up || "ROW" in up) continue
                            if (BleUuids.ELLIPTICAL_NAME_HINTS.any { it in up } || BleUuids.FTMS_SERVICE in d.serviceUuids) {
                                best = d
                                if ("ELLIPT" in up || "CROSS" in up || "EL5" in up || "EL9" in up) break
                            }
                        }
                    }
                }
            }
            best?.let { connectEquipment(it.address) }
        }

        if (hrAddress == null && !hrConnecting) {
            val prefHr = settings.preferredHr.trim().uppercase()
            var bestHr: DiscoveredBleDevice? = null
            if (prefHr.isNotEmpty()) {
                bestHr = discovered.values.firstOrNull { d ->
                    d.address != eqAddress && (prefHr in d.name.uppercase() || prefHr == d.address.uppercase())
                }
            }
            if (bestHr == null) {
                bestHr = discovered.values.firstOrNull { d ->
                    d.address != eqAddress && (d.isVenuMatch || BleUuids.HRS_SERVICE in d.serviceUuids)
                }
            }
            bestHr?.let { connectHr(it.address) }
        }
    }

    fun connectEquipment(address: String) {
        val dev = rawDevices[address] ?: adapter?.getRemoteDevice(address) ?: return
        if (eqAddress != null && eqAddress != address) {
            disconnectEquipment(restartScan = false)
        }
        eqAddress = address
        eqConnecting = true
        eqGattReady = false
        ftmsCpChar = null
        propWriteChar = null
        domyosRx.reset()
        val info = discovered[address]
        _equipmentName.value = info?.name ?: address
        _equipmentStatus.value = "Connecting to ${_equipmentName.value}..."
        eqGatt = dev.connectGatt(context, false, equipmentGattCallback, BluetoothDevice.TRANSPORT_LE)
    }

    fun disconnectEquipment(restartScan: Boolean = true) {
        eqQueue.clear()
        try { eqGatt?.disconnect() } catch (_: Exception) {}
        try { eqGatt?.close() } catch (_: Exception) {}
        eqGatt = null
        eqAddress = null
        eqConnecting = false
        eqGattReady = false
        ftmsCpChar = null
        propWriteChar = null
        lastSentLevel = -1
        lastSentGrade = -999.0
        lastWriteTs = 0.0
        _equipmentConnected.value = false
        _equipmentName.value = "Not Connected"
        _equipmentStatus.value = "Scanning for ${getMode().label} equipment..."
        if (restartScan) triggerScan()
    }

    fun connectHr(address: String) {
        val dev = rawDevices[address] ?: adapter?.getRemoteDevice(address) ?: return
        if (hrAddress != null && hrAddress != address) disconnectHr()
        hrAddress = address
        hrConnecting = true
        hrGattReady = false
        val info = discovered[address]
        _hrName.value = info?.name ?: address
        _hrStatus.value = "Connecting to ${_hrName.value}..."
        hrGatt = dev.connectGatt(context, false, hrGattCallback, BluetoothDevice.TRANSPORT_LE)
    }

    fun disconnectHr() {
        hrQueue.clear()
        try { hrGatt?.disconnect() } catch (_: Exception) {}
        try { hrGatt?.close() } catch (_: Exception) {}
        hrGatt = null
        hrAddress = null
        hrConnecting = false
        hrGattReady = false
        _hrConnected.value = false
        _hrName.value = "Not Connected"
        _hrStatus.value = "Garmin watch disconnected (scanning...)"
    }

    private fun enableNotify(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, queue: GattOpQueue, useIndication: Boolean = false) {
        queue.enqueue {
            gatt.setCharacteristicNotification(chrc, true)
            val cccd = chrc.getDescriptor(BleUuids.CCCD)
            if (cccd != null) {
                val value = if (useIndication) BluetoothGattDescriptor.ENABLE_INDICATION_VALUE
                else BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    gatt.writeDescriptor(cccd, value)
                } else {
                    @Suppress("DEPRECATION")
                    cccd.value = value
                    @Suppress("DEPRECATION")
                    gatt.writeDescriptor(cccd)
                }
            } else {
                queue.onOpComplete()
            }
        }
    }

    private fun writeChar(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, payload: ByteArray, queue: GattOpQueue, noResponse: Boolean = false) {
        queue.enqueue {
            val writeType = if (noResponse) BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
            else BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                gatt.writeCharacteristic(chrc, payload, writeType)
            } else {
                @Suppress("DEPRECATION")
                chrc.writeType = writeType
                @Suppress("DEPRECATION")
                chrc.value = payload
                @Suppress("DEPRECATION")
                gatt.writeCharacteristic(chrc)
            }
        }
    }

    private fun readChar(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, queue: GattOpQueue) {
        queue.enqueue { gatt.readCharacteristic(chrc) }
    }

    private val equipmentGattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                eqConnecting = false
                _equipmentStatus.value = "Connected (${_equipmentName.value}) — Resolving GATT..."
                gatt.discoverServices()
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                eqQueue.clear()
                try { gatt.close() } catch (_: Exception) {}
                if (eqGatt === gatt) {
                    eqGatt = null
                    eqAddress = null
                    eqConnecting = false
                    eqGattReady = false
                    ftmsCpChar = null
                    propWriteChar = null
                    lastSentLevel = -1
                    lastSentGrade = -999.0
                    lastWriteTs = 0.0
                    _equipmentConnected.value = false
                    _equipmentStatus.value = "Equipment disconnected (scanning...)"
                }
            }
        }

        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) return
            var foundAny = false
            for (svc in gatt.services) {
                for (chrc in svc.characteristics) {
                    when (chrc.uuid) {
                        BleUuids.INDOOR_BIKE_DATA,
                        BleUuids.TREADMILL_DATA,
                        BleUuids.CROSS_TRAINER_DATA,
                        BleUuids.ROWER_DATA,
                        BleUuids.FTMS_STATUS,
                        BleUuids.CPS_MEASUREMENT,
                        BleUuids.DOMYOS_ISSC_NOTIFY,
                        BleUuids.DOMYOS_FFF1_NOTIFY -> {
                            foundAny = true
                            enableNotify(gatt, chrc, eqQueue, useIndication = false)
                        }
                        BleUuids.FTMS_CONTROL_POINT -> {
                            foundAny = true
                            ftmsCpChar = chrc
                            val hasInd = (chrc.properties and BluetoothGattCharacteristic.PROPERTY_INDICATE) != 0
                            enableNotify(gatt, chrc, eqQueue, useIndication = hasInd)
                        }
                        BleUuids.DOMYOS_ISSC_WRITE, BleUuids.DOMYOS_FFF2_WRITE -> {
                            foundAny = true
                            propWriteChar = chrc
                        }
                        BleUuids.SUPPORTED_SPEED_RANGE,
                        BleUuids.SUPPORTED_INCLINE_RANGE,
                        BleUuids.SUPPORTED_RES_RANGE,
                        BleUuids.FTMS_FEATURE -> {
                            readChar(gatt, chrc, eqQueue)
                        }
                    }
                }
            }
            if (!foundAny) return
            eqGattReady = true
            _equipmentConnected.value = true
            _equipmentStatus.value = "Connected (${_equipmentName.value})"
            lastSentLevel = -1
            lastSentGrade = -999.0
            lastWriteTs = 0.0
            if (ftmsCpChar != null && getMode() in listOf(ActivityMode.BIKE, ActivityMode.WALK)) {
                writeFtms(byteArrayOf(0x00)) // Request Control
                scope.launch { delay(300L); writeFtms(byteArrayOf(0x07)) } // Start/Resume
            }
            if (propWriteChar != null) {
                scope.launch {
                    for (frame in BleUuids.DOMYOS_INIT_SEQUENCE) {
                        writeDomyosFrame(frame)
                        delay(120L)
                    }
                }
            }
            scope.launch {
                delay(700L)
                onEquipmentReady()
            }
        }

        override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
            eqQueue.onOpComplete()
        }

        override fun onCharacteristicWrite(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            eqQueue.onOpComplete()
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicRead(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, status: Int) {
            @Suppress("DEPRECATION")
            handleEqRead(chrc.uuid, chrc.value ?: ByteArray(0))
            eqQueue.onOpComplete()
        }

        override fun onCharacteristicRead(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, value: ByteArray, status: Int) {
            handleEqRead(chrc.uuid, value)
            eqQueue.onOpComplete()
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicChanged(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic) {
            @Suppress("DEPRECATION")
            handleEqNotify(chrc.uuid, chrc.value ?: ByteArray(0))
        }

        override fun onCharacteristicChanged(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, value: ByteArray) {
            handleEqNotify(chrc.uuid, value)
        }
    }

    private fun handleEqRead(uuid: UUID, raw: ByteArray) {
        if (raw.size < 6) return
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
        when (uuid) {
            BleUuids.SUPPORTED_SPEED_RANGE -> {
                val mn = bb.short.toInt() and 0xFFFF
                val mx = bb.short.toInt() and 0xFFFF
                walkTel.minSpeedKmh = max(0.5, mn / 100.0)
                walkTel.maxSpeedKmh = min(25.0, mx / 100.0)
            }
            BleUuids.SUPPORTED_INCLINE_RANGE -> {
                val mn = bb.short.toInt()
                val mx = bb.short.toInt()
                walkTel.minInclinePct = max(-10.0, mn / 10.0)
                walkTel.maxInclinePct = min(30.0, mx / 10.0)
            }
            BleUuids.SUPPORTED_RES_RANGE -> {
                val mn = bb.short.toInt()
                val mx = bb.short.toInt()
                val inc = bb.short.toInt() and 0xFFFF
                val isTenths = mx > 40
                bikeTel.resIsTenths = isTenths
                bikeTel.minRes = max(1.0, if (isTenths) mn / 10.0 else mn.toDouble())
                bikeTel.maxRes = if (isTenths) mx / 10.0 else mx.toDouble()
                bikeTel.resStep = max(0.1, if (isTenths) inc / 10.0 else inc.toDouble())
            }
            BleUuids.FTMS_FEATURE -> {
                if (raw.size >= 8) {
                    bb.int // fitness machine features
                    val targetFeat = bb.int
                    bikeTel.supportsSimMode = (targetFeat and (1 shl 13)) != 0
                    bikeTel.supportsTargetRes = (targetFeat and (1 shl 2)) != 0
                }
            }
        }
    }

    private fun handleEqNotify(uuid: UUID, raw: ByteArray) {
        val nowS = System.currentTimeMillis() / 1000.0
        when (uuid) {
            BleUuids.FTMS_CONTROL_POINT -> {
                if (raw.size >= 3 && (raw[0].toInt() and 0xFF) == 0x80 &&
                    (raw[1].toInt() and 0xFF) in listOf(0x04, 0x11) && (raw[2].toInt() and 0xFF) == 0x05
                ) {
                    lastSentLevel = -1
                    writeFtms(byteArrayOf(0x00))
                    writeFtms(byteArrayOf(0x07))
                }
            }
            BleUuids.INDOOR_BIKE_DATA -> {
                FtmsParsers.parseFtmsIndoorBikeData(raw, bikeTel, nowS)
                if (getMode() == ActivityMode.ELLIPTICAL) {
                    ellipticalTel.protocolUsed = "FTMS 0x2AD2 (Bike Fallback)"
                    ellipticalTel.lastPacketTs = nowS
                    ellipticalTel.instSpeedKmh = bikeTel.instSpeedKmh
                    ellipticalTel.cadenceSpm = bikeTel.cadenceRpm * 2.0
                    if (bikeTel.nativeDistanceM != null) ellipticalTel.nativeDistanceM = bikeTel.nativeDistanceM
                    if (bikeTel.powerWatts != null) ellipticalTel.instPowerWatts = bikeTel.powerWatts
                    if (bikeTel.resistanceLevel != null) ellipticalTel.nativeLevel = bikeTel.resistanceLevel
                    if (bikeTel.bikeHrBpm != null) ellipticalTel.ellipticalHrBpm = bikeTel.bikeHrBpm
                }
            }
            BleUuids.TREADMILL_DATA -> FtmsParsers.parseFtmsTreadmillData(raw, walkTel, nowS)
            BleUuids.CROSS_TRAINER_DATA -> FtmsParsers.parseFtmsCrossTrainerData(raw, ellipticalTel, nowS)
            BleUuids.ROWER_DATA -> FtmsParsers.parseFtmsRowerData(raw, rowTel, nowS)
            BleUuids.CPS_MEASUREMENT -> {
                if (raw.size >= 4) {
                    val pwr = ByteBuffer.wrap(raw, 2, 2).order(ByteOrder.LITTLE_ENDIAN).short.toInt()
                    if (pwr >= 0) {
                        bikeTel.powerWatts = pwr
                        bikeTel.lastPacketTs = nowS
                    }
                }
            }
            BleUuids.DOMYOS_ISSC_NOTIFY, BleUuids.DOMYOS_FFF1_NOTIFY -> {
                for (frame in domyosRx.feed(raw)) {
                    bikeTel.protocolUsed = "Domyos UART (0xF0 0xBC)"
                    bikeTel.lastPacketTs = nowS
                    if (getMode() == ActivityMode.ROW) {
                        rowTel.lastPacketTs = nowS
                        rowTel.strokeRateSpm = frame.cadenceOrSpm.toDouble()
                        if (frame.speedKmh > 0.0) {
                            val spdMps = frame.speedKmh / 3.6
                            rowTel.instPace500mS = if (spdMps > 0.2) 500.0 / spdMps else null
                        }
                        if (frame.level > 0) rowTel.nativeLevel = frame.level
                    } else if (getMode() == ActivityMode.ELLIPTICAL) {
                        ellipticalTel.protocolUsed = "Domyos UART (0xF0 0xBC)"
                        ellipticalTel.lastPacketTs = nowS
                        ellipticalTel.instSpeedKmh = frame.speedKmh
                        ellipticalTel.cadenceSpm = frame.cadenceOrSpm * 2.0
                        if (frame.level > 0) ellipticalTel.nativeLevel = frame.level
                    } else {
                        bikeTel.instSpeedKmh = frame.speedKmh
                        bikeTel.cadenceRpm = frame.cadenceOrSpm.toDouble()
                        if (frame.level > 0) bikeTel.resistanceLevel = frame.level
                    }
                }
            }
        }
    }

    private val hrGattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                hrConnecting = false
                _hrStatus.value = "Connected (${_hrName.value}) — Resolving HR..."
                gatt.discoverServices()
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                hrQueue.clear()
                try { gatt.close() } catch (_: Exception) {}
                if (hrGatt === gatt) {
                    hrGatt = null
                    hrAddress = null
                    hrConnecting = false
                    hrGattReady = false
                    _hrConnected.value = false
                    _hrStatus.value = "Garmin watch disconnected (scanning...)"
                }
            }
        }

        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) return
            var foundHr = false
            for (svc in gatt.services) {
                for (chrc in svc.characteristics) {
                    if (chrc.uuid == BleUuids.HR_MEASUREMENT) {
                        foundHr = true
                        enableNotify(gatt, chrc, hrQueue, useIndication = false)
                    } else if (chrc.uuid == BleUuids.BATTERY_LEVEL) {
                        readChar(gatt, chrc, hrQueue)
                    }
                }
            }
            if (foundHr) {
                hrGattReady = true
                _hrConnected.value = true
                _hrStatus.value = "Connected (${_hrName.value})"
            }
        }

        override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
            hrQueue.onOpComplete()
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicRead(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, status: Int) {
            @Suppress("DEPRECATION")
            val v = chrc.value
            if (chrc.uuid == BleUuids.BATTERY_LEVEL && v != null && v.isNotEmpty()) {
                onHrBattery(v[0].toInt() and 0xFF)
            }
            hrQueue.onOpComplete()
        }

        override fun onCharacteristicRead(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, value: ByteArray, status: Int) {
            if (chrc.uuid == BleUuids.BATTERY_LEVEL && value.isNotEmpty()) {
                onHrBattery(value[0].toInt() and 0xFF)
            }
            hrQueue.onOpComplete()
        }

        @Deprecated("Deprecated in API 33")
        override fun onCharacteristicChanged(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic) {
            @Suppress("DEPRECATION")
            val v = chrc.value ?: return
            if (chrc.uuid == BleUuids.HR_MEASUREMENT) {
                val (bpm, rr) = FtmsParsers.parseHrMeasurement(v)
                if (bpm != null) onHrUpdate(bpm, rr)
            }
        }

        override fun onCharacteristicChanged(gatt: BluetoothGatt, chrc: BluetoothGattCharacteristic, value: ByteArray) {
            if (chrc.uuid == BleUuids.HR_MEASUREMENT) {
                val (bpm, rr) = FtmsParsers.parseHrMeasurement(value)
                if (bpm != null) onHrUpdate(bpm, rr)
            }
        }
    }

    private fun writeFtms(payload: ByteArray) {
        val gatt = eqGatt ?: return
        val chrc = ftmsCpChar ?: return
        writeChar(gatt, chrc, payload, eqQueue, noResponse = false)
    }

    private fun writeDomyosFrame(frame: ByteArray) {
        val gatt = eqGatt ?: return
        val chrc = propWriteChar ?: return
        var i = 0
        while (i < frame.size) {
            val end = min(frame.size, i + BleUuids.DOMYOS_ATT_CHUNK)
            writeChar(gatt, chrc, frame.copyOfRange(i, end), eqQueue, noResponse = true)
            i = end
        }
    }

    /**
     * Pushes bike resistance (FTMS 0x11 grade or discrete level FTMS 0x04 / Domyos 0xF0 0xAD).
     * Never writes resistance to the Rower or Treadmill. Returns true if write was dispatched.
     */
    fun applyAutoResistance(gradePct: Double, targetLevel: Int, force: Boolean = false): Boolean {
        if (getMode() != ActivityMode.BIKE) return false
        if (!eqGattReady) return false
        val nowS = System.currentTimeMillis() / 1000.0
        if (!force && (nowS - lastWriteTs) < 4.0) return false
        val rMode = getSettings().resistanceMode
        val useSim = ftmsCpChar != null && (rMode == "sim" || (rMode == "auto" && bikeTel.supportsSimMode))
        if (!force) {
            if (useSim && abs(gradePct - lastSentGrade) < 0.6) return false
            if (!useSim && targetLevel == lastSentLevel) return false
        }
        lastWriteTs = nowS
        lastSentLevel = targetLevel
        lastSentGrade = gradePct
        scope.launch {
            writeMutex.withLock {
                if (useSim) {
                    writeFtms(FtmsParsers.buildFtmsSimGradePayload(gradePct))
                } else {
                    val clamped = targetLevel.coerceIn(1, 100)
                    if (propWriteChar != null) {
                        writeDomyosFrame(FtmsParsers.buildDomyos23ByteAdFrame(clamped))
                    }
                    if (ftmsCpChar != null) {
                        writeFtms(FtmsParsers.buildFtmsTargetLevelPayload(clamped, bikeTel.resIsTenths))
                    }
                }
            }
        }
        return true
    }

    fun sendTreadmillStart() {
        if (!eqGattReady) return
        writeFtms(byteArrayOf(0x00))
        writeFtms(byteArrayOf(0x07))
    }

    fun sendTreadmillPause() {
        if (!eqGattReady) return
        writeFtms(byteArrayOf(0x08, 0x02))
    }

    fun sendTreadmillStop() {
        if (!eqGattReady) return
        writeFtms(byteArrayOf(0x08, 0x01))
    }

    fun sendTreadmillSpeed(speedKmh: Double) {
        if (getMode() != ActivityMode.WALK || !eqGattReady) return
        val rawSpd = (speedKmh * 100.0).roundToInt().coerceIn(0, 65534)
        val payload = ByteBuffer.allocate(3).order(ByteOrder.LITTLE_ENDIAN).put(0x02).putShort(rawSpd.toShort()).array()
        writeFtms(byteArrayOf(0x00))
        writeFtms(payload)
    }

    fun sendTreadmillIncline(inclinePct: Double) {
        if (getMode() != ActivityMode.WALK || !eqGattReady) return
        val rawInc = (inclinePct * 10.0).roundToInt().coerceIn(-32767, 32766)
        val payload = ByteBuffer.allocate(3).order(ByteOrder.LITTLE_ENDIAN).put(0x03).putShort(rawInc.toShort()).array()
        writeFtms(byteArrayOf(0x00))
        writeFtms(payload)
    }
}

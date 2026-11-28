package com.wifimic.app

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.google.android.material.button.MaterialButton
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var wifiModeBtn: MaterialButton
    private lateinit var btModeBtn: MaterialButton
    private lateinit var pcBadgeContainer: LinearLayout
    private lateinit var pcBadge: TextView
    private lateinit var connectButton: MaterialButton
    private lateinit var pulseRing: View
    private lateinit var levelMeter: ProgressBar
    private lateinit var liveChip: TextView
    private lateinit var statusText: TextView
    private lateinit var muteButton: MaterialButton
    private lateinit var actionSecondaryButton: MaterialButton
    private lateinit var manualIpCard: LinearLayout
    private lateinit var manualIpInput: EditText

    private val executor = Executors.newSingleThreadExecutor()
    private var currentMode = MicStreamService.MODE_WIFI
    private var discoveredPc: DiscoveredPc? = null
    private var selectedBtDevice: BluetoothDevice? = null
    private var isStreaming = false
    private var isMuted = false

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { grants ->
        val micGranted = grants[Manifest.permission.RECORD_AUDIO] == true ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

        if (currentMode == MicStreamService.MODE_BLUETOOTH && !hasBluetoothPermission()) {
            statusText.text = "Bluetooth permission is required to connect to your PC."
            return@registerForActivityResult
        }

        if (currentMode == MicStreamService.MODE_BLUETOOTH && selectedBtDevice == null) {
            loadPairedBluetoothDevices(showPickerIfMultiple = false)
        }

        if (micGranted) {
            startSelectedMode()
        } else {
            statusText.text = "Microphone permission is required to stream voice."
        }
    }

    private val levelReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val level = intent?.getIntExtra(MicStreamService.EXTRA_LEVEL, 0) ?: 0
            val live = intent?.getBooleanExtra(MicStreamService.EXTRA_STREAMING, false) ?: false
            val msg = intent?.getStringExtra(MicStreamService.EXTRA_STATUS)
            isStreaming = live
            levelMeter.progress = level
            val scale = if (live) 1.0f + (level / 100.0f) * 0.22f else 1.0f
            pulseRing.scaleX = scale
            pulseRing.scaleY = scale
            if (!msg.isNullOrBlank()) {
                statusText.text = msg
            }
            updateUiState()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        wifiModeBtn = findViewById(R.id.wifiModeBtn)
        btModeBtn = findViewById(R.id.btModeBtn)
        pcBadgeContainer = findViewById(R.id.pcBadgeContainer)
        pcBadge = findViewById(R.id.pcBadge)
        connectButton = findViewById(R.id.connectButton)
        pulseRing = findViewById(R.id.pulseRing)
        levelMeter = findViewById(R.id.levelMeter)
        liveChip = findViewById(R.id.liveChip)
        statusText = findViewById(R.id.statusText)
        muteButton = findViewById(R.id.muteButton)
        actionSecondaryButton = findViewById(R.id.actionSecondaryButton)
        manualIpCard = findViewById(R.id.manualIpCard)
        manualIpInput = findViewById(R.id.manualIpInput)

        val prefs = getSharedPreferences("wifimic_prefs", Context.MODE_PRIVATE)
        val savedIp = prefs.getString("last_pc_ip", "") ?: ""
        if (savedIp.isNotBlank()) {
            manualIpInput.setText(savedIp)
        }

        wifiModeBtn.setOnClickListener { switchMode(MicStreamService.MODE_WIFI) }
        btModeBtn.setOnClickListener { switchMode(MicStreamService.MODE_BLUETOOTH) }
        connectButton.setOnClickListener { onMainButtonClicked() }
        muteButton.setOnClickListener { toggleMute() }

        pcBadgeContainer.setOnClickListener {
            if (currentMode == MicStreamService.MODE_BLUETOOTH) {
                pickBluetoothPc()
            } else {
                scanForWifiPc()
            }
        }

        actionSecondaryButton.setOnClickListener {
            if (currentMode == MicStreamService.MODE_BLUETOOTH) {
                pickBluetoothPc()
            } else {
                scanForWifiPc()
            }
        }

        switchMode(MicStreamService.MODE_WIFI)
    }

    override fun onStart() {
        super.onStart()
        val filter = IntentFilter(MicStreamService.BROADCAST_LEVEL)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(levelReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            registerReceiver(levelReceiver, filter)
        }
    }

    override fun onStop() {
        super.onStop()
        try { unregisterReceiver(levelReceiver) } catch (_: Exception) {}
    }

    private fun hasBluetoothPermission(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) ==
                PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    private fun switchMode(mode: String) {
        if (isStreaming) {
            stopServiceStream()
        }
        currentMode = mode
        val isWifi = mode == MicStreamService.MODE_WIFI

        wifiModeBtn.backgroundTintList = ColorStateList.valueOf(
            ContextCompat.getColor(this, if (isWifi) R.color.accent_blue else R.color.bg_dark)
        )
        wifiModeBtn.setTextColor(
            ContextCompat.getColor(this, if (isWifi) R.color.bg_dark else R.color.text_muted)
        )

        btModeBtn.backgroundTintList = ColorStateList.valueOf(
            ContextCompat.getColor(this, if (!isWifi) R.color.accent_blue else R.color.bg_dark)
        )
        btModeBtn.setTextColor(
            ContextCompat.getColor(this, if (!isWifi) R.color.bg_dark else R.color.text_muted)
        )

        manualIpCard.visibility = if (isWifi) View.VISIBLE else View.GONE
        actionSecondaryButton.text = if (isWifi) "Rescan WiFi" else "Select PC"

        if (isWifi) {
            scanForWifiPc()
        } else {
            if (hasBluetoothPermission()) {
                loadPairedBluetoothDevices(showPickerIfMultiple = false)
            } else {
                pcBadge.text = "Tap Connect or Select PC to allow Bluetooth"
                statusText.text = "Pair your phone & PC in Bluetooth settings once, then connect here."
            }
        }
    }

    private fun scanForWifiPc() {
        pcBadge.text = "Searching for PC on WiFi..."
        statusText.text = "Make sure WifiMic PC app is started on the same WiFi"
        executor.execute {
            val found = LanDiscovery.findPc(timeoutMs = 2200)
            runOnUiThread {
                if (currentMode != MicStreamService.MODE_WIFI) return@runOnUiThread
                discoveredPc = found
                if (found != null) {
                    pcBadge.text = "WiFi PC: ${found.name} (${found.ip})"
                    statusText.text = "PC found! Tap CONNECT & SPEAK."
                    getSharedPreferences("wifimic_prefs", Context.MODE_PRIVATE)
                        .edit().putString("last_pc_ip", found.ip).apply()
                } else {
                    pcBadge.text = "Waiting for WiFi PC..."
                    statusText.text = "Start WifiMic on Windows, then tap Connect."
                }
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun loadPairedBluetoothDevices(showPickerIfMultiple: Boolean) {
        val btMgr = getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
        val adapter = btMgr.adapter
        if (adapter == null || !adapter.isEnabled) {
            pcBadge.text = "Bluetooth is OFF"
            statusText.text = "Turn ON Bluetooth on both your phone and Windows PC."
            selectedBtDevice = null
            return
        }

        val bonded = adapter.bondedDevices?.toList().orEmpty()
        if (bonded.isEmpty()) {
            pcBadge.text = "No paired PC found"
            statusText.text = "Open Android Bluetooth settings and pair your Windows PC first."
            selectedBtDevice = null
            return
        }

        val prefs = getSharedPreferences("wifimic_prefs", Context.MODE_PRIVATE)
        val savedAddr = prefs.getString("last_bt_addr", "")

        if (!showPickerIfMultiple) {
            selectedBtDevice = bonded.firstOrNull { it.address == savedAddr } ?: bonded.first()
            pcBadge.text = "Bluetooth PC: ${selectedBtDevice?.name ?: selectedBtDevice?.address} (tap to change)"
            statusText.text = "Ready! Tap CONNECT & SPEAK (works without WiFi)."
            return
        }

        val names = bonded.map { "${it.name ?: "Unknown Device"}\n${it.address}" }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("Select Paired Windows PC")
            .setItems(names) { _, which ->
                val picked = bonded[which]
                selectedBtDevice = picked
                prefs.edit().putString("last_bt_addr", picked.address).apply()
                pcBadge.text = "Bluetooth PC: ${picked.name ?: picked.address} (tap to change)"
                statusText.text = "Selected ${picked.name ?: picked.address}. Tap CONNECT & SPEAK."
            }
            .show()
    }

    private fun pickBluetoothPc() {
        if (!hasBluetoothPermission()) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                permissionLauncher.launch(arrayOf(Manifest.permission.BLUETOOTH_CONNECT))
            }
            return
        }
        loadPairedBluetoothDevices(showPickerIfMultiple = true)
    }

    private fun onMainButtonClicked() {
        if (isStreaming) {
            stopServiceStream()
            return
        }

        val needed = mutableListOf<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            needed.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED
        ) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (currentMode == MicStreamService.MODE_BLUETOOTH &&
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            !hasBluetoothPermission()
        ) {
            needed.add(Manifest.permission.BLUETOOTH_CONNECT)
        }

        if (needed.isNotEmpty()) {
            permissionLauncher.launch(needed.toTypedArray())
        } else {
            startSelectedMode()
        }
    }

    @SuppressLint("MissingPermission")
    private fun startSelectedMode() {
        if (currentMode == MicStreamService.MODE_BLUETOOTH) {
            if (selectedBtDevice == null) {
                loadPairedBluetoothDevices(showPickerIfMultiple = false)
            }
            val dev = selectedBtDevice
            if (dev == null) {
                statusText.text = "Pair your Windows PC in Bluetooth settings first."
                return
            }
            val intent = Intent(this, MicStreamService::class.java).apply {
                action = MicStreamService.ACTION_START
                putExtra(MicStreamService.EXTRA_MODE, MicStreamService.MODE_BLUETOOTH)
                putExtra(MicStreamService.EXTRA_BT_ADDRESS, dev.address)
                putExtra(MicStreamService.EXTRA_PC_NAME, dev.name ?: dev.address)
                putExtra(MicStreamService.EXTRA_MUTED, isMuted)
            }
            ContextCompat.startForegroundService(this, intent)
            isStreaming = true
            updateUiState()
            statusText.text = "Connecting Bluetooth to ${dev.name ?: dev.address}..."
            return
        }

        // WiFi mode
        val pc = discoveredPc
        if (pc != null) {
            startWifiService(pc)
            return
        }

        statusText.text = "Finding your PC on WiFi..."
        executor.execute {
            val found = LanDiscovery.findPc(timeoutMs = 2000)
            runOnUiThread {
                if (found != null) {
                    discoveredPc = found
                    pcBadge.text = "WiFi PC: ${found.name} (${found.ip})"
                    startWifiService(found)
                } else {
                    val manualIp = manualIpInput.text.toString().trim()
                    if (manualIp.isNotEmpty()) {
                        getSharedPreferences("wifimic_prefs", Context.MODE_PRIVATE)
                            .edit().putString("last_pc_ip", manualIp).apply()
                        val manualPc = DiscoveredPc("PC ($manualIp)", manualIp, 5555, 48000)
                        pcBadge.text = "Manual PC: $manualIp"
                        startWifiService(manualPc)
                    } else {
                        statusText.text = "PC not found on WiFi. Tap Open Firewall on PC or switch to Bluetooth."
                    }
                }
            }
        }
    }

    private fun startWifiService(pc: DiscoveredPc) {
        val intent = Intent(this, MicStreamService::class.java).apply {
            action = MicStreamService.ACTION_START
            putExtra(MicStreamService.EXTRA_MODE, MicStreamService.MODE_WIFI)
            putExtra(MicStreamService.EXTRA_PC_IP, pc.ip)
            putExtra(MicStreamService.EXTRA_UDP_PORT, pc.udpPort)
            putExtra(MicStreamService.EXTRA_SAMPLE_RATE, pc.sampleRate)
            putExtra(MicStreamService.EXTRA_PC_NAME, pc.name)
            putExtra(MicStreamService.EXTRA_MUTED, isMuted)
        }
        ContextCompat.startForegroundService(this, intent)
        isStreaming = true
        updateUiState()
        statusText.text = "LIVE via WiFi — ${pc.name}"
    }

    private fun toggleMute() {
        isMuted = !isMuted
        muteButton.text = if (isMuted) "Unmute" else "Mute"
        if (isStreaming) {
            val intent = Intent(this, MicStreamService::class.java).apply {
                action = MicStreamService.ACTION_SET_MUTE
                putExtra(MicStreamService.EXTRA_MUTED, isMuted)
            }
            startService(intent)
        }
        updateUiState()
    }

    private fun stopServiceStream() {
        val intent = Intent(this, MicStreamService::class.java).apply {
            action = MicStreamService.ACTION_STOP
        }
        startService(intent)
        isStreaming = false
        levelMeter.progress = 0
        pulseRing.scaleX = 1.0f
        pulseRing.scaleY = 1.0f
        updateUiState()
        statusText.text = "Stopped. Tap Connect to resume."
    }

    private fun updateUiState() {
        if (isStreaming) {
            connectButton.text = "STOP\nMIC"
            connectButton.backgroundTintList = ColorStateList.valueOf(
                ContextCompat.getColor(this, R.color.accent_red)
            )
            connectButton.setTextColor(ContextCompat.getColor(this, R.color.text_main))
            connectButton.iconTint = ColorStateList.valueOf(
                ContextCompat.getColor(this, R.color.text_main)
            )
            liveChip.text = if (isMuted) "MUTED" else "LIVE"
            liveChip.setTextColor(
                ContextCompat.getColor(
                    this,
                    if (isMuted) R.color.accent_amber else R.color.accent_green
                )
            )
        } else {
            connectButton.text = "CONNECT\n& SPEAK"
            connectButton.backgroundTintList = ColorStateList.valueOf(
                ContextCompat.getColor(this, R.color.accent_green)
            )
            connectButton.setTextColor(ContextCompat.getColor(this, R.color.bg_dark))
            connectButton.iconTint = ColorStateList.valueOf(
                ContextCompat.getColor(this, R.color.bg_dark)
            )
            liveChip.text = "IDLE"
            liveChip.setTextColor(ContextCompat.getColor(this, R.color.text_muted))
        }
    }
}

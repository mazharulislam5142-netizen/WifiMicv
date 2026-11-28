package com.wifimic.app

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothSocket
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.Process
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationCompat
import java.io.OutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs

class MicStreamService : Service() {

    companion object {
        const val ACTION_START = "com.wifimic.app.START"
        const val ACTION_STOP = "com.wifimic.app.STOP"
        const val ACTION_SET_MUTE = "com.wifimic.app.SET_MUTE"

        const val EXTRA_MODE = "mode"
        const val MODE_WIFI = "wifi"
        const val MODE_BLUETOOTH = "bluetooth"

        const val EXTRA_PC_IP = "pc_ip"
        const val EXTRA_UDP_PORT = "udp_port"
        const val EXTRA_SAMPLE_RATE = "sample_rate"
        const val EXTRA_PC_NAME = "pc_name"
        const val EXTRA_BT_ADDRESS = "bt_address"
        const val EXTRA_MUTED = "muted"

        const val BROADCAST_LEVEL = "com.wifimic.app.LEVEL"
        const val EXTRA_LEVEL = "level"
        const val EXTRA_STREAMING = "streaming"
        const val EXTRA_STATUS = "status"

        private const val CHANNEL_ID = "wifimic_live_channel"
        private const val NOTIFICATION_ID = 1001
        private const val WIFI_FRAME_SAMPLES = 480 // 10ms at 48 kHz
        private const val BT_SAMPLE_RATE = 24000   // 24 kHz HD wideband voice (384 kbps)
        private const val BT_FRAME_SAMPLES = 480   // 20ms at 24 kHz
        private val SPP_UUID: UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")
    }

    private val running = AtomicBoolean(false)
    private val muted = AtomicBoolean(false)
    private var streamThread: Thread? = null
    private var wakeLock: PowerManager.WakeLock? = null
    @Volatile
    private var activeBtSocket: BluetoothSocket? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                val mode = intent.getStringExtra(EXTRA_MODE) ?: MODE_WIFI
                val pcName = intent.getStringExtra(EXTRA_PC_NAME) ?: "Windows PC"
                muted.set(intent.getBooleanExtra(EXTRA_MUTED, false))

                if (mode == MODE_BLUETOOTH) {
                    val btAddr = intent.getStringExtra(EXTRA_BT_ADDRESS) ?: return START_NOT_STICKY
                    startBluetoothStreaming(btAddr, pcName)
                } else {
                    val ip = intent.getStringExtra(EXTRA_PC_IP) ?: return START_NOT_STICKY
                    val port = intent.getIntExtra(EXTRA_UDP_PORT, 5555)
                    val sampleRate = intent.getIntExtra(EXTRA_SAMPLE_RATE, 48000)
                    startWifiStreaming(ip, port, sampleRate, pcName)
                }
            }
            ACTION_SET_MUTE -> {
                muted.set(intent.getBooleanExtra(EXTRA_MUTED, false))
            }
            ACTION_STOP -> {
                stopStreaming()
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    private fun createNotification(title: String, text: String): Notification {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "WifiMic Live Microphone",
                NotificationManager.IMPORTANCE_LOW
            )
            val mgr = getSystemService(NotificationManager::class.java)
            mgr.createNotificationChannel(channel)
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(title)
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_mic)
            .setOngoing(true)
            .build()
    }

    private fun startForegroundWithLock(title: String, text: String) {
        val notification = createNotification(title, text)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }

        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "WifiMic::MicStreamLock")
        wakeLock?.acquire(4 * 60 * 60 * 1000L)
    }

    private fun startWifiStreaming(ip: String, port: Int, sampleRate: Int, pcName: String) {
        if (running.getAndSet(true)) return

        if (ActivityCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            running.set(false)
            stopSelf()
            return
        }

        startForegroundWithLock("WifiMic Active (WiFi)", "Streaming live voice to $pcName")

        streamThread = Thread {
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            var recorder: AudioRecord? = null
            var socket: DatagramSocket? = null
            try {
                val frameBytes = WIFI_FRAME_SAMPLES * 2
                val minBuf = AudioRecord.getMinBufferSize(
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT
                )
                val bufSize = maxOf(minBuf, frameBytes * 4)

                recorder = AudioRecord(
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufSize
                )

                val targetAddr = InetAddress.getByName(ip)
                socket = DatagramSocket()

                val pcmBuf = ByteArray(frameBytes)
                val silentBuf = ByteArray(frameBytes)
                val packetBuf = ByteArray(12 + frameBytes)
                packetBuf[0] = 'W'.code.toByte()
                packetBuf[1] = 'M'.code.toByte()
                packetBuf[2] = 'I'.code.toByte()
                packetBuf[3] = 'C'.code.toByte()

                val headerView = ByteBuffer.wrap(packetBuf, 4, 8).order(ByteOrder.LITTLE_ENDIAN)
                var seq = 0
                var uiCounter = 0

                recorder.startRecording()
                emitUpdate(0, true, "LIVE via WiFi — $pcName (works with screen off)")

                while (running.get()) {
                    val read = recorder.read(pcmBuf, 0, frameBytes)
                    if (read > 0) {
                        headerView.putInt(0, seq++)
                        headerView.putInt(4, sampleRate)
                        val src = if (muted.get()) silentBuf else pcmBuf
                        System.arraycopy(src, 0, packetBuf, 12, read)

                        val pkt = DatagramPacket(packetBuf, 12 + read, targetAddr, port)
                        socket.send(pkt)

                        uiCounter++
                        if (uiCounter >= 4) {
                            uiCounter = 0
                            val peak = if (muted.get()) 0 else computePeakPercent(pcmBuf, read)
                            emitUpdate(peak, true, null)
                        }
                    }
                }
            } catch (e: Exception) {
                emitUpdate(0, false, "WiFi error: ${e.message}")
            } finally {
                try { recorder?.stop() } catch (_: Exception) {}
                try { recorder?.release() } catch (_: Exception) {}
                try { socket?.close() } catch (_: Exception) {}
                running.set(false)
                emitUpdate(0, false, null)
            }
        }.apply {
            name = "WifiMic-WiFiCapture"
            start()
        }
    }

    @SuppressLint("MissingPermission")
    private fun connectBluetoothSocket(device: BluetoothDevice): BluetoothSocket? {
        // 1. Try direct RFCOMM channels 4, 5, 6 (matches Windows Python AF_BLUETOOTH server)
        for (ch in intArrayOf(4, 5, 6)) {
            if (!running.get()) return null
            try {
                val method = device.javaClass.getMethod("createRfcommSocket", Int::class.javaPrimitiveType)
                val sock = method.invoke(device, ch) as BluetoothSocket
                sock.connect()
                return sock
            } catch (_: Exception) {
            }
        }
        // 2. Fallback: standard SPP UUID
        try {
            val sock = device.createRfcommSocketToServiceRecord(SPP_UUID)
            sock.connect()
            return sock
        } catch (_: Exception) {
        }
        return null
    }

    @SuppressLint("MissingPermission")
    private fun startBluetoothStreaming(btAddress: String, pcName: String) {
        if (running.getAndSet(true)) return

        if (ActivityCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            running.set(false)
            stopSelf()
            return
        }

        startForegroundWithLock("WifiMic Active (Bluetooth)", "Streaming HD voice to $pcName")

        streamThread = Thread {
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            var recorder: AudioRecord? = null
            var btSocket: BluetoothSocket? = null
            try {
                emitUpdate(0, true, "Connecting Bluetooth to $pcName...")
                val btMgr = getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
                val adapter: BluetoothAdapter? = btMgr.adapter
                if (adapter == null || !adapter.isEnabled) {
                    emitUpdate(0, false, "Please turn ON Bluetooth on your phone.")
                    return@Thread
                }

                val device = adapter.getRemoteDevice(btAddress)
                btSocket = connectBluetoothSocket(device)
                if (btSocket == null) {
                    emitUpdate(
                        0,
                        false,
                        "Bluetooth could not connect. Make sure WifiMic PC is running & paired."
                    )
                    return@Thread
                }
                activeBtSocket = btSocket
                val outStream: OutputStream = btSocket.outputStream

                val frameBytes = BT_FRAME_SAMPLES * 2
                val minBuf = AudioRecord.getMinBufferSize(
                    BT_SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT
                )
                val bufSize = maxOf(minBuf, frameBytes * 4)

                recorder = AudioRecord(
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                    BT_SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufSize
                )

                val pcmBuf = ByteArray(frameBytes)
                val silentBuf = ByteArray(frameBytes)
                // Framed Bluetooth packet: 4B 'WMBT' + 4B sampleRate + 2B length + PCM
                val framePacket = ByteArray(10 + frameBytes)
                framePacket[0] = 'W'.code.toByte()
                framePacket[1] = 'M'.code.toByte()
                framePacket[2] = 'B'.code.toByte()
                framePacket[3] = 'T'.code.toByte()

                val headerView = ByteBuffer.wrap(framePacket, 4, 6).order(ByteOrder.LITTLE_ENDIAN)
                var uiCounter = 0

                recorder.startRecording()
                emitUpdate(0, true, "LIVE via Bluetooth (HD 24kHz) — $pcName")

                while (running.get()) {
                    val read = recorder.read(pcmBuf, 0, frameBytes)
                    if (read > 0) {
                        headerView.putInt(0, BT_SAMPLE_RATE)
                        headerView.putShort(4, read.toShort())
                        val src = if (muted.get()) silentBuf else pcmBuf
                        System.arraycopy(src, 0, framePacket, 10, read)

                        outStream.write(framePacket, 0, 10 + read)

                        uiCounter++
                        if (uiCounter >= 2) {
                            uiCounter = 0
                            val peak = if (muted.get()) 0 else computePeakPercent(pcmBuf, read)
                            emitUpdate(peak, true, null)
                        }
                    }
                }
            } catch (e: Exception) {
                if (running.get()) {
                    emitUpdate(0, false, "Bluetooth disconnected: ${e.message}")
                }
            } finally {
                try { recorder?.stop() } catch (_: Exception) {}
                try { recorder?.release() } catch (_: Exception) {}
                try { btSocket?.close() } catch (_: Exception) {}
                activeBtSocket = null
                running.set(false)
                emitUpdate(0, false, null)
                stopSelf()
            }
        }.apply {
            name = "WifiMic-BluetoothCapture"
            start()
        }
    }

    private fun computePeakPercent(pcm: ByteArray, length: Int): Int {
        var maxAmp = 0
        var i = 0
        while (i + 1 < length) {
            val lo = pcm[i].toInt() and 0xFF
            val hi = pcm[i + 1].toInt()
            val sample = (hi shl 8) or lo
            val amp = abs(sample)
            if (amp > maxAmp) maxAmp = amp
            i += 2
        }
        return ((maxAmp / 32767.0) * 100.0).toInt().coerceIn(0, 100)
    }

    private fun emitUpdate(level: Int, streaming: Boolean, status: String?) {
        val intent = Intent(BROADCAST_LEVEL).apply {
            setPackage(packageName)
            putExtra(EXTRA_LEVEL, level)
            putExtra(EXTRA_STREAMING, streaming)
            if (status != null) putExtra(EXTRA_STATUS, status)
        }
        sendBroadcast(intent)
    }

    private fun stopStreaming() {
        running.set(false)
        try { activeBtSocket?.close() } catch (_: Exception) {}
        activeBtSocket = null
        streamThread?.join(600)
        streamThread = null
        try {
            if (wakeLock?.isHeld == true) wakeLock?.release()
        } catch (_: Exception) {}
        wakeLock = null
        emitUpdate(0, false, "Stopped. Tap Connect to resume.")
    }

    override fun onDestroy() {
        stopStreaming()
        super.onDestroy()
    }
}

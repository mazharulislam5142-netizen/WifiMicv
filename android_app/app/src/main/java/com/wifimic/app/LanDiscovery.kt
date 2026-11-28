package com.wifimic.app

import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketTimeoutException

data class DiscoveredPc(
    val name: String,
    val ip: String,
    val udpPort: Int,
    val sampleRate: Int
)

object LanDiscovery {
    private const val DISCOVERY_PORT = 5556
    private const val MAGIC = "WIFIMIC_DISCOVER_V1"

    fun findPc(timeoutMs: Int = 2200): DiscoveredPc? {
        var socket: DatagramSocket? = null
        return try {
            socket = DatagramSocket().apply {
                broadcast = true
                soTimeout = timeoutMs
            }

            val probeBytes = MAGIC.toByteArray(Charsets.UTF_8)
            val broadcastAddr = InetAddress.getByName("255.255.255.255")
            val sendPacket = DatagramPacket(probeBytes, probeBytes.size, broadcastAddr, DISCOVERY_PORT)
            socket.send(sendPacket)

            val recvBuf = ByteArray(1024)
            val recvPacket = DatagramPacket(recvBuf, recvBuf.size)
            socket.receive(recvPacket)

            val jsonText = String(recvPacket.data, 0, recvPacket.length, Charsets.UTF_8)
            val json = JSONObject(jsonText)
            if (json.optString("app") != "WifiMic") return null

            DiscoveredPc(
                name = json.optString("name", "Windows PC"),
                ip = json.optString("ip", recvPacket.address.hostAddress ?: ""),
                udpPort = json.optInt("udp_port", 5555),
                sampleRate = json.optInt("sample_rate", 48000)
            )
        } catch (_: SocketTimeoutException) {
            null
        } catch (_: Exception) {
            null
        } finally {
            socket?.close()
        }
    }
}

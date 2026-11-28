(() => {
  const micBtn = document.getElementById("micBtn");
  const btnLabel = document.getElementById("btnLabel");
  const statusText = document.getElementById("statusText");
  const metaText = document.getElementById("metaText");
  const levelRing = document.getElementById("levelRing");

  let isLive = false;
  let ws = null;
  let audioCtx = null;
  let mediaStream = null;
  let workletNode = null;
  let wakeLock = null;
  let packetsSent = 0;

  async function requestWakeLock() {
    if ("wakeLock" in navigator) {
      try {
        wakeLock = await navigator.wakeLock.request("screen");
      } catch (_) {}
    }
  }

  function releaseWakeLock() {
    if (wakeLock) {
      try { wakeLock.release(); } catch (_) {}
      wakeLock = null;
    }
  }

  async function startMic() {
    try {
      statusText.textContent = "Requesting microphone...";
      mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 48000,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });

      const wsScheme = location.protocol === "https:" ? "wss" : "ws";
      const wsUrl = `${wsScheme}://${location.host}/ws`;
      statusText.textContent = "Connecting to PC...";

      ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";

      ws.onopen = async () => {
        try {
          audioCtx = new (window.AudioContext || window.webkitAudioContext)({
            sampleRate: 48000,
            latencyHint: "interactive",
          });
          await audioCtx.audioWorklet.addModule("/pcm-worklet.js");

          ws.send(JSON.stringify({ sampleRate: audioCtx.sampleRate }));

          const source = audioCtx.createMediaStreamSource(mediaStream);
          workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor");

          packetsSent = 0;
          workletNode.port.onmessage = (event) => {
            const { pcm, peak } = event.data;
            const scale = 1 + Math.min(0.38, peak * 0.9);
            levelRing.style.transform = `scale(${scale.toFixed(3)})`;
            if (ws && ws.readyState === WebSocket.OPEN) {
              ws.send(pcm);
              packetsSent++;
              if (packetsSent % 50 === 0) {
                metaText.textContent = `Live • ${audioCtx.sampleRate / 1000} kHz • ${packetsSent} frames`;
              }
            }
          };

          source.connect(workletNode);
          // Connect to destination with zero gain? No—worklet runs when connected to a silent gain node
          const silentGain = audioCtx.createGain();
          silentGain.gain.value = 0;
          workletNode.connect(silentGain);
          silentGain.connect(audioCtx.destination);

          isLive = true;
          micBtn.classList.add("live");
          btnLabel.textContent = "STOP MIC";
          statusText.textContent = "LIVE — Streaming to PC";
          metaText.textContent = `Connected at ${audioCtx.sampleRate / 1000} kHz`;
          await requestWakeLock();
        } catch (err) {
          stopMic("Audio engine error: " + err.message);
        }
      };

      ws.onerror = () => {
        stopMic("Connection failed. Check same WiFi & PC app running.");
      };

      ws.onclose = () => {
        if (isLive) {
          stopMic("Disconnected from PC");
        }
      };
    } catch (err) {
      stopMic("Mic permission denied or HTTPS required: " + err.message);
    }
  }

  function stopMic(message = "Stopped") {
    isLive = false;
    micBtn.classList.remove("live");
    btnLabel.textContent = "START MIC";
    levelRing.style.transform = "scale(1)";
    statusText.textContent = message;
    metaText.textContent = "Tap the button above to speak";

    if (workletNode) {
      try { workletNode.disconnect(); } catch (_) {}
      workletNode = null;
    }
    if (audioCtx) {
      try { audioCtx.close(); } catch (_) {}
      audioCtx = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    if (ws) {
      try { ws.close(); } catch (_) {}
      ws = null;
    }
    releaseWakeLock();
  }

  micBtn.addEventListener("click", () => {
    if (isLive) {
      stopMic("Mic stopped");
    } else {
      startMic();
    }
  });
})();

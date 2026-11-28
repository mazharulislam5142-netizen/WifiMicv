class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.chunkSize = 480; // 10ms at 48kHz
    this.buffer = new Int16Array(this.chunkSize);
    this.offset = 0;
    this.peak = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const channel = input[0];

    for (let i = 0; i < channel.length; i++) {
      const s = Math.max(-1, Math.min(1, channel[i]));
      const abs = Math.abs(s);
      if (abs > this.peak) this.peak = abs;
      this.buffer[this.offset++] = s < 0 ? s * 0x8000 : s * 0x7fff;

      if (this.offset >= this.chunkSize) {
        const out = this.buffer.slice(0);
        this.port.postMessage({ pcm: out.buffer, peak: this.peak }, [out.buffer]);
        this.offset = 0;
        this.peak = 0;
      }
    }
    return true;
  }
}

registerProcessor("pcm-capture-processor", PcmCaptureProcessor);

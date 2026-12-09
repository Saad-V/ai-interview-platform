/* global AudioWorkletProcessor, sampleRate, registerProcessor */
class InterviewPcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(1600);
    this.offset = 0;
    this.position = 0;
    this.total = 0;
    this.samples = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel) return true;
    for (const sample of channel) {
      this.total += sample;
      this.samples += 1;
      this.position += 16000;
      while (this.position >= sampleRate) {
        this.position -= sampleRate;
        const value = Math.max(-1, Math.min(1, this.total / this.samples));
        this.frame[this.offset++] = value * (value < 0 ? 32768 : 32767);
        if (this.offset === this.frame.length) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
          this.frame = new Int16Array(1600);
          this.offset = 0;
        }
      }
      if (this.position < 16000) {
        this.total = 0;
        this.samples = 0;
      }
    }
    return true;
  }
}

registerProcessor('interview-pcm', InterviewPcm);

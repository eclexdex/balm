/* BALM microphone tap (AudioWorklet), loaded by /static/shell/onboard_mic.js.
 * Runs on the audio thread: copies the microphone's mono samples into blocks of 2048 and
 * posts each block to the page, which keeps them in memory until the recording is sent to
 * BALM's own server as a WAV. Nothing here touches the network or any storage. */
const BLOCK = 2048;

class BalmMicTap extends AudioWorkletProcessor {
  constructor() {
    super();
    this.block = new Float32Array(BLOCK);
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel || !channel.length) return true;
    let at = 0;
    while (at < channel.length) {
      const take = Math.min(BLOCK - this.filled, channel.length - at);
      this.block.set(channel.subarray(at, at + take), this.filled);
      this.filled += take;
      at += take;
      if (this.filled === BLOCK) {
        this.port.postMessage(this.block);
        this.block = new Float32Array(BLOCK);
        this.filled = 0;
      }
    }
    return true;
  }
}

registerProcessor('balm-mic', BalmMicTap);

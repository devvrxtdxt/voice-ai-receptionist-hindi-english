// Audio worklets: small programs that run on the browser's AUDIO thread, separate from
// the page, so sound never stutters while the page is busy drawing.
//
// mic-capture: turns the mic's decimal samples (-1.0 to 1.0) into 16-bit whole numbers
//              and sends them to the page in 20 ms chunks (320 samples at 16 kHz).
// speaker:     plays queued 16-bit chunks from the server. "clear" empties the queue
//              instantly: that's how an interruption silences the bot mid-word.

class MicCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Int16Array(320);
    this.n = 0;
  }

  process(inputs) {
    const ch = inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      this.buf[this.n++] = s < 0 ? s * 32768 : s * 32767;
      if (this.n === 320) {
        this.port.postMessage(this.buf.buffer, [this.buf.buffer]);  // hand over, don't copy
        this.buf = new Int16Array(320);
        this.n = 0;
      }
    }
    return true;
  }
}

class Speaker extends AudioWorkletProcessor {
  constructor() {
    super();
    this.queue = [];
    this.pos = 0;
    this.port.onmessage = (e) => {
      if (e.data === "clear") { this.queue = []; this.pos = 0; }
      else this.queue.push(new Int16Array(e.data));
    };
  }

  process(_inputs, outputs) {
    const out = outputs[0][0];
    for (let i = 0; i < out.length; i++) {
      if (!this.queue.length) { out[i] = 0; continue; }
      const chunk = this.queue[0];
      out[i] = chunk[this.pos++] / 32768;
      if (this.pos >= chunk.length) { this.queue.shift(); this.pos = 0; }
    }
    // Tell the page when the bot's voice starts or stops (exact, instead of guessing).
    const playing = this.queue.length > 0;
    if (playing !== this.playing) {
      this.playing = playing;
      this.port.postMessage({ playing });
    }
    return true;
  }
}

registerProcessor("mic-capture", MicCapture);
registerProcessor("speaker", Speaker);

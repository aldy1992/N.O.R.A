/**
 * J.A.R.V.I.S. Procedural Sci-Fi Sound Synthesizer (Web Audio API)
 * Generates holographic UI chirps, boot hums, radar sweeps, and timer alarms without external MP3 assets.
 */
class JarvisSFX {
  constructor() {
    this.ctx = null;
    this.enabled = true;
  }

  init() {
    if (!this.ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.ctx = new AudioCtx();
    }
    if (this.ctx.state === "suspended") {
      this.ctx.resume();
    }
  }

  playTone(freq, duration = 0.08, type = "sine", gainVal = 0.08, slideTo = null) {
    if (!this.enabled) return;
    this.init();
    const now = this.ctx.currentTime;
    const osc = this.ctx.createOscillator();
    const gain = this.ctx.createGain();

    osc.type = type;
    osc.frequency.setValueAtTime(freq, now);
    if (slideTo) {
      osc.frequency.exponentialRampToValueAtTime(slideTo, now + duration);
    }

    gain.gain.setValueAtTime(gainVal, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + duration);

    osc.connect(gain);
    gain.connect(this.ctx.destination);
    osc.start(now);
    osc.stop(now + duration);
  }

  bootSequence() {
    if (!this.enabled) return;
    this.playTone(180, 0.35, "sawtooth", 0.06, 620);
    setTimeout(() => this.playTone(880, 0.1, "sine", 0.07, 1320), 220);
    setTimeout(() => this.playTone(1320, 0.16, "triangle", 0.08, 1760), 340);
  }

  wakeChirp() {
    if (!this.enabled) return;
    this.playTone(740, 0.07, "sine", 0.08, 1180);
    setTimeout(() => this.playTone(1180, 0.09, "sine", 0.08, 1560), 75);
  }

  processTick() {
    if (!this.enabled) return;
    this.playTone(1420, 0.04, "triangle", 0.05, 980);
  }

  commandAck() {
    if (!this.enabled) return;
    this.playTone(960, 0.06, "sine", 0.07);
    setTimeout(() => this.playTone(1440, 0.11, "sine", 0.07), 65);
  }

  timerAlarm() {
    if (!this.enabled) return;
    [0, 160, 320, 480].forEach((delay, idx) => {
      setTimeout(() => {
        this.playTone(idx % 2 === 0 ? 1200 : 1650, 0.12, "square", 0.07);
      }, delay);
    });
  }
}

window.jarvisSFX = new JarvisSFX();

/**
 * N.O.R.A. 5D Living Cyan Android Head HUD (v12.0 — Elastic Biomechanical Lip & Facial Mesh Engine)
 * Renders Nora's cyan android head (/assets/nora_head.png) with Live2D-style 60fps elastic facial deformation:
 *  - Elastic Upper & Lower Lips: raised-cosine bell-curve lip parting anchored seamlessly at the mouth corners (zero rigid cutout!)
 *  - Dynamic Viseme Width & Rounding: lips pucker/narrow inward on 'O/U' low-formant vowels and stretch wide on 'E/A/S' high-formants,
 *    with surrounding cheek & nasolabial silicone skin flexing smoothly in 2D
 *  - Realistic Humanoid Oral Cavity: shaded inner mouth, upper & lower teeth rows, articulated tongue motion, and glossy lip cushion rims
 *  - Living Robotic Camera Eyes, Natural Cyan Eyelid Blinks, Voice-Reactive Vents & 5D Holographic Halo
 */
class NoraAndroid5DHUD {
  constructor(canvasId) {
    this.canvas = document.getElementById(canvasId);
    this.ctx = this.canvas.getContext("2d");
    this.state = "STANDBY"; // STANDBY | LISTENING | PROCESSING | SPEAKING
    this.theme = "standard"; // standard | stealth | combat
    this.time = 0;

    // Web Audio API Real-Time FFT Spectrum
    this.audioCtx = null;
    this.analyser = null;
    this.dataArray = null;
    this.sourceMap = new WeakMap();
    this.voiceEnergy = 0;
    this.lowEnergy = 0;
    this.midEnergy = 0;
    this.highEnergy = 0;

    // Elastic Biomechanical Speech Muscles (4-way Up/Down/Left/Right)
    this.jawOpen = 0;       // 0..1 vertical central mouth opening
    this.upperLipLift = 0;  // 0..1 Cupid's bow upward curl
    this.lipStretch = 0;    // -1 (pucker 'OO/U') .. +1 (wide spread 'EE/I')
    this.lipShiftX = 0;     // -5..+5 subtle organic horizontal mouth flex
    this.tongueLift = 0;    // 0..1 alveolar/palatal tongue elevation
    this.smileAmount = 0.22; // 0..1 warm natural corner + cheek smile
    this.hairSwayX = 0;     // organic secondary inertia for shoulder-length hair
    this.doubleBlinkQueued = false;
    this.poseMode = 0;
    this.leanZ = 0;
    this.leanZVel = 0;
    this.poseLeanZ = 0;
    this.gestureShake = 0;
    this.gestureNodMult = 1;
    this.yaw = 0;
    this.pitch = 0;
    this.roll = 0;
    this.targetYaw = 0;
    this.targetPitch = 0;
    this.targetRoll = 0;

    // Critically-Damped Organic Head & Torso Spring Physics (Human Conversational Flow)
    this.prevVoiceEnergy = 0;
    this.yawVel = 0;
    this.pitchVel = 0;
    this.rollVel = 0;
    this.torsoX = 0;
    this.torsoY = 0;
    this.torsoRoll = 0;
    this.poseYaw = 0;
    this.posePitch = 0;
    this.poseRoll = 0.015;
    this.nextPoseAt = 30;
    this.lastNodAt = -100;
    this.nodOffset = 0;
    this.nodVel = 0;
    this.headTilt = 0;
    this.headSwayX = 0;
    this.headTurnSkew = 1;
    this.browLift = 0;
    this.wasSpeaking = false;
    this.isLaughing = false;
    this.speechText = "";
    this.speechAudio = null;
    this.speechStartMs = 0;

    // Natural Robotic Blinking & Micro-Saccades
    this.blinkProgress = 0;
    this.isBlinking = false;
    this.blinkPhase = 0;
    this.nextBlinkAt = 120;
    this.gazeX = 0;
    this.gazeY = 0;
    this.targetGazeX = 0;
    this.targetGazeY = 0;
    this.nextGazeAt = 80;

    // Load Articulated Transparent Female AI Head & Torso (1024 x 1024 synchronized coordinate space)
    this.imgFull = new Image();
    this.imgTorso = new Image();
    this.isHeadLoaded = false;
    this.isTorsoLoaded = false;
    this.imgFull.onload = () => {
      this.isHeadLoaded = true;
      this._uploadHeadTexture();
    };
    this.imgTorso.onload = () => {
      this.isTorsoLoaded = true;
    };
    this.imgFull.src = "/assets/nora_head_v4.png?v=45.0";
    this.imgTorso.src = "/assets/nora_torso_v4.png?v=45.0";

    // Exact Calibrated Anatomical Landmarks in 1024 x 1024 Source Image Space
    this.NAT_W = 1024;
    this.NAT_H = 1024;
    this.L = {
      eyeL: [426, 395],
      eyeR: [594, 395],
      eyeRx: 40,
      eyeRy: 16,
      irisR: 18,
      mouthLeftX: 447,
      mouthRightX: 576,
      mouthCenterX: 511.5,
      mouthSplitY: 565.5,
      chinPlateY: 604,
      chinBottomY: 660,
      neckPivotX: 512,
      neckPivotY: 642,
      neckCore: [607, 883, 46, 28],
    };

    // True GPU WebGL 2D Deformable Triangle Mesh Renderer (replaces 1D vertical strip slicing)
    this._initFaceWebGL();

    // 5D Parallax Spatial Particles
    this.particles = [];
    for (let i = 0; i < 42; i++) {
      this.particles.push({
        angle: (i / 42) * Math.PI * 2 + Math.random() * 0.3,
        dist: 145 + Math.random() * 140,
        yOff: (Math.random() - 0.5) * 320,
        speed: (Math.random() * 0.007 + 0.003) * (i % 2 === 0 ? 1 : -1),
        size: Math.random() * 1.9 + 0.8,
        phase: Math.random() * Math.PI * 2,
      });
    }

    this.fftEl = document.getElementById("fft-freq-val");
    this.lipEl = document.getElementById("lip-sync-val");

    this.syncCanvasSize = this.syncCanvasSize.bind(this);
    this.syncCanvasSize();
    if (typeof ResizeObserver !== "undefined" && this.canvas?.parentElement) {
      this._resizeObs = new ResizeObserver(() => this.syncCanvasSize());
      this._resizeObs.observe(this.canvas.parentElement);
    }
    window.addEventListener("resize", this.syncCanvasSize);

    this.animate = this.animate.bind(this);
    requestAnimationFrame(this.animate);
  }

  syncCanvasSize() {
    if (!this.canvas || !this.canvas.parentElement) return;
    const rect = this.canvas.parentElement.getBoundingClientRect();
    const w = Math.max(300, Math.round(rect.width));
    const h = Math.max(340, Math.round(rect.height));
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
  }

  setState(newState, subtext = "") {
    this.state = newState;
    if (newState !== "SPEAKING") {
      this.speechText = "";
      this.speechAudio = null;
      this.isLaughing = false;
    }
    const badge = document.getElementById("hud-state-badge");
    const sub = document.getElementById("hud-substate");
    if (badge) badge.textContent = newState;
    if (sub && subtext) sub.textContent = subtext;
  }

  setSpeechChunk(text, audioEl = null) {
    this.speechText = (text || "").replace(/[^a-zA-Z0-9\u00C0-\u017F\s,.!?'-]/g, " ");
    this.speechAudio = audioEl || null;
    this.speechStartMs = performance.now();
    this.isLaughing = /\b(ha+ha+|he+he+|hi+hi+|wkwk+|ahaha|hahaha+|hehehe+)\b/i.test(text || "");
  }

  _sampleTextViseme() {
    const txt = (this.speechText || "").trim();
    if (!txt) return null;

    let u = 0;
    const audio = this.speechAudio;
    if (audio && Number.isFinite(audio.duration) && audio.duration > 0.12) {
      u = Math.max(0, Math.min(0.999, audio.currentTime / audio.duration));
    } else {
      const estSec = Math.max(0.8, txt.length / 14.5);
      const elapsedSec = (performance.now() - this.speechStartMs) / 1000;
      u = Math.max(0, Math.min(0.999, elapsedSec / estSec));
    }

    const pos = u * (txt.length - 1);
    const i0 = Math.floor(pos);
    const i1 = Math.min(txt.length - 1, i0 + 1);
    const frac = pos - i0;
    const s = frac * frac * (3 - 2 * frac);

    const charShape = (ch) => {
      const c = (ch || " ").toLowerCase();
      if (c === "a" || c === "á" || c === "à") return { open: 0.72, stretch: 0.15, upper: 0.56, tongue: 0.14 };
      if (c === "e" || c === "é" || c === "è") return { open: 0.48, stretch: 0.68, upper: 0.42, tongue: 0.36 };
      if (c === "i" || c === "í") return { open: 0.36, stretch: 0.88, upper: 0.34, tongue: 0.50 };
      if (c === "o" || c === "ó") return { open: 0.60, stretch: -0.80, upper: 0.46, tongue: 0.20 };
      if (c === "u" || c === "w" || c === "ú") return { open: 0.45, stretch: -0.92, upper: 0.38, tongue: 0.24 };
      if (c === "b" || c === "m" || c === "p") return { open: 0.02, stretch: 0.02, upper: 0.02, tongue: 0.04 };
      if (c === "f" || c === "v") return { open: 0.18, stretch: 0.32, upper: 0.22, tongue: 0.15 };
      if ("tdnlrlszcj".includes(c)) return { open: 0.34, stretch: 0.30, upper: 0.34, tongue: 0.64 };
      if ("kghyq".includes(c)) return { open: 0.46, stretch: 0.12, upper: 0.36, tongue: 0.28 };
      if (c === "," || c === "." || c === "!" || c === "?") return { open: 0.04, stretch: 0.0, upper: 0.04, tongue: 0.04 };
      return { open: 0.14, stretch: 0.08, upper: 0.14, tongue: 0.12 };
    };

    const p0 = charShape(txt[i0]);
    const p1 = charShape(txt[i1]);
    return {
      open: p0.open * (1 - s) + p1.open * s,
      stretch: p0.stretch * (1 - s) + p1.stretch * s,
      upper: p0.upper * (1 - s) + p1.upper * s,
      tongue: p0.tongue * (1 - s) + p1.tongue * s,
    };
  }

  setTheme(mode) {
    this.theme = mode;
    document.body.className = `theme-${mode}`;
    document.querySelectorAll(".mode-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === mode);
    });
  }

  resumeAudioContext() {
    try {
      if (this.audioCtx && this.audioCtx.state === "suspended") {
        this.audioCtx.resume();
      }
    } catch (e) {}
  }

  async connectAudioElement(audioEl) {
    try {
      if (!this.audioCtx) {
        const AudioContext = window.AudioContext || window.webkitAudioContext;
        this.audioCtx = new AudioContext();
        this.analyser = this.audioCtx.createAnalyser();
        this.analyser.fftSize = 256;
        this.analyser.smoothingTimeConstant = 0.42;
        this.dataArray = new Uint8Array(this.analyser.frequencyBinCount);
      }
      if (this.audioCtx.state === "suspended") {
        await this.audioCtx.resume().catch(() => {});
      }
      // Attach MediaElementSource once AudioContext is running so live voice FFT drives natural mouth/head flow
      if (this.audioCtx.state === "running" && !this.sourceMap.has(audioEl)) {
        const src = this.audioCtx.createMediaElementSource(audioEl);
        src.connect(this.analyser);
        this.analyser.connect(this.audioCtx.destination);
        this.sourceMap.set(audioEl, src);
      }
    } catch (e) {
      // Smooth procedural multi-formant syllable engine drives elastic lips if fallback is active
    }
  }

  getPalette() {
    if (this.theme === "combat") {
      return { glow: "#ff2a54", rgb: "255, 42, 84", accent: "#ffcc00", dim: "rgba(255, 42, 84, 0.24)" };
    }
    if (this.theme === "stealth") {
      return { glow: "#ffb703", rgb: "255, 183, 3", accent: "#00f3ff", dim: "rgba(255, 183, 3, 0.24)" };
    }
    return { glow: "#00f3ff", rgb: "0, 243, 255", accent: "#ffb703", dim: "rgba(0, 243, 255, 0.24)" };
  }

  updateMotion() {
    let low = 0;
    let mid = 0;
    let high = 0;
    let avg = 0;

    const hasWebAudio = Boolean(
      this.speechAudio &&
      this.audioCtx &&
      this.audioCtx.state === "running" &&
      this.sourceMap.has(this.speechAudio)
    );
    const audioPlayingNow = this.speechAudio
      ? !this.speechAudio.paused && !this.speechAudio.ended && this.speechAudio.currentTime > 0.015 && this.speechAudio.readyState >= 2
      : true;
    const isActuallyVoicing = this.state === "SPEAKING" && audioPlayingNow;

    if (this.analyser && isActuallyVoicing && this.dataArray) {
      this.analyser.getByteFrequencyData(this.dataArray);
      // Focus strictly on active human vocal spectrum bins (1..24 = ~170Hz..4500Hz), ignoring dead ultrasonic bins
      let lowPeak = 0, lowSum = 0;
      let midPeak = 0, midSum = 0;
      let highPeak = 0, highSum = 0;
      for (let i = 1; i <= 7; i++) {
        const v = this.dataArray[i];
        lowSum += v;
        if (v > lowPeak) lowPeak = v;
      }
      for (let i = 8; i <= 18; i++) {
        const v = this.dataArray[i];
        midSum += v;
        if (v > midPeak) midPeak = v;
      }
      for (let i = 19; i <= 34; i++) {
        const v = this.dataArray[i];
        highSum += v;
        if (v > highPeak) highPeak = v;
      }
      low = (lowSum / 7) * 0.55 + lowPeak * 0.45;
      mid = (midSum / 11) * 0.55 + midPeak * 0.45;
      high = (highSum / 16) * 0.55 + highPeak * 0.45;
      avg = (low * 0.48 + mid * 0.36 + high * 0.16);
    }

    // Only synthesize fallback cadence for Web SpeechSynthesis (where no MediaElement Audio exists);
    // NEVER inject fake mouth movement while MP3/TTS audio is silent, paused, or still buffering!
    if (isActuallyVoicing && !hasWebAudio && !this.speechAudio) {
      const t = this.time;
      const breathPocket = Math.max(0.15, Math.min(1.0, 0.72 + 0.48 * Math.sin(t * 0.051 + Math.sin(t * 0.019) * 1.2)));
      const sylEnv = Math.max(
        0,
        0.58 * Math.sin(t * 0.24) + 0.42 * Math.sin(t * 0.41 + 0.85) + 0.22 * Math.cos(t * 0.15)
      );
      low = sylEnv * breathPocket * 195;
      mid = sylEnv * breathPocket * (155 + 55 * Math.cos(t * 0.33));
      high = sylEnv * (95 + 65 * Math.abs(Math.sin(t * 0.51)));
      avg = (low + mid + high) / 3;
    } else if (this.state === "LISTENING") {
      low = 10 + Math.sin(this.time * 0.08) * 4;
      mid = 8 + Math.cos(this.time * 0.11) * 3;
      high = 6;
      avg = 8;
    } else if (this.state === "PROCESSING") {
      low = 22 + Math.sin(this.time * 0.16) * 8;
      mid = 26 + Math.cos(this.time * 0.21) * 10;
      high = 18;
      avg = 22;
    }

    // Responsive speech energy normalization
    const comp = (val, ceil) => Math.pow(Math.min(1, Math.max(0, val / ceil)), 0.62);
    this.voiceEnergy += (comp(avg, 56) - this.voiceEnergy) * 0.46;
    this.lowEnergy += (comp(low, 66) - this.lowEnergy) * 0.48;
    this.midEnergy += (comp(mid, 60) - this.midEnergy) * 0.46;
    this.highEnergy += (comp(high, 58) - this.highEnergy) * 0.40;

    const voiceDelta = Math.max(0, this.voiceEnergy - this.prevVoiceEnergy);
    this.prevVoiceEnergy = this.voiceEnergy;

    // Gate strictly by real audio output when WebAudio is attached: silence (avg < 5) closes mouth immediately!
    const soundActive = hasWebAudio ? avg >= 5 : isActuallyVoicing;
    if (isActuallyVoicing && soundActive) {
      const phon = this._sampleTextViseme();
      const fftOpen = Math.min(0.76, Math.max(0, (this.lowEnergy * 0.56 + this.midEnergy * 0.44) * 0.96));
      const fftStretch = Math.max(
        -0.85,
        Math.min(0.85, ((this.highEnergy * 1.15 - this.lowEnergy * 0.55) / (this.lowEnergy + this.midEnergy + 0.25)) + Math.sin(this.time * 0.16) * 0.42)
      );

      let rawOpen, rawStretch, rawUpper, rawTongue;
      if (phon) {
        // Real sound amplitude scales the exact phoneme shape being pronounced at audio.currentTime
        const soundScale = hasWebAudio ? Math.min(1.18, Math.max(0.0, this.voiceEnergy * 1.25)) : 0.92;
        rawOpen = Math.min(0.78, Math.max(0, phon.open * soundScale * 0.80 + fftOpen * 0.28));
        rawStretch = phon.stretch * 0.84 + fftStretch * 0.16;
        rawUpper = Math.min(0.68, phon.upper * soundScale * 0.84 + fftOpen * 0.18);
        rawTongue = phon.tongue;
      } else {
        rawOpen = fftOpen;
        rawStretch = fftStretch;
        rawUpper = Math.min(0.62, fftOpen * 0.72 + this.highEnergy * 0.22);
        rawTongue = Math.min(0.75, this.midEnergy * 0.45 + this.highEnergy * 0.35);
      }

      const chuckleOpen = this.isLaughing ? (Math.sin(this.time * 0.42) * 0.14 + 0.16) : 0;
      const laughStretch = this.isLaughing ? 0.18 : 0;
      this.jawOpen += (Math.min(0.84, rawOpen + chuckleOpen) - this.jawOpen) * (rawOpen > this.jawOpen ? 0.52 : 0.42);
      this.upperLipLift += (Math.min(0.76, rawUpper + (this.isLaughing ? 0.12 : 0)) - this.upperLipLift) * 0.44;
      this.lipStretch += (Math.min(0.95, rawStretch + laughStretch) - this.lipStretch) * 0.38;

      const openGate = Math.min(1, this.jawOpen * 2.2);
      const rawShiftX = (Math.sin(this.time * 0.12 + 0.4) * 1.25 + Math.cos(this.time * 0.21) * 0.75) * openGate;
      this.lipShiftX += (rawShiftX - this.lipShiftX) * 0.30;
      this.tongueLift += (rawTongue - this.tongueLift) * 0.34;
    } else {
      this.jawOpen += (0 - this.jawOpen) * 0.35;
      this.upperLipLift += (0 - this.upperLipLift) * 0.35;
      this.lipStretch += (0 - this.lipStretch) * 0.30;
      this.lipShiftX += (0 - this.lipShiftX) * 0.30;
      this.tongueLift += (0 - this.tongueLift) * 0.30;
    }
    // Dynamic warm natural smile (glowing warmth when speaking & joyful beam when laughing!)
    const targetSmile =
      this.state === "SPEAKING"
        ? (this.isLaughing
            ? Math.min(0.98, 0.88 + Math.sin(this.time * 0.36) * 0.08)
            : Math.min(0.86, 0.56 + this.voiceEnergy * 0.28 + Math.sin(this.time * 0.032) * 0.06))
        : this.state === "LISTENING"
        ? 0.34
        : this.state === "PROCESSING"
        ? 0.14
        : 0.20;
    this.smileAmount += (targetSmile - this.smileAmount) * 0.08;

    // Varied Expressive 15-Gesture Conversational Head Choreography while speaking (anchored cervical spine + 2.5D turn!)
    if (this.state === "SPEAKING") {
      if (!this.wasSpeaking || this.time >= this.nextPoseAt) {
        this.wasSpeaking = true;
        const gestures = [
          { y: +7,  r: +0.068, p: +3.8, z: +0.024, shk: 0.0, nod: 1.0 },  // 1. Warm Attentive Lean-In
          { y: -12, r: -0.092, p: -1.8, z: +0.014, shk: 0.0, nod: 0.8 },  // 2. Curious Left Tilt
          { y: +11, r: +0.095, p: -2.8, z: +0.012, shk: 0.0, nod: 0.9 },  // 3. Playful Right Cock
          { y: +2,  r: +0.024, p: +6.8, z: +0.020, shk: 0.0, nod: 1.45 }, // 4. Affirmative Double Nod
          { y: -9,  r: +0.062, p: -6.0, z: -0.008, shk: 0.0, nod: 0.7 },  // 5. Thoughtful Chin Lift Left
          { y: 0,   r: -0.030, p: +2.6, z: +0.032, shk: 0.0, nod: 1.05 }, // 6. Engaged Forward Smile
          { y: -5,  r: +0.096, p: +3.4, z: +0.016, shk: 0.0, nod: 1.0 },  // 7. Empathetic Ear-Tilt Right
          { y: -15, r: -0.068, p: +4.5, z: +0.010, shk: 0.0, nod: 1.15 }, // 8. Expressive Glance Left & Dip
          { y: +15, r: +0.066, p: -4.2, z: +0.012, shk: 0.0, nod: 1.15 }, // 9. Expressive Glance Right & Lift
          { y: -11, r: +0.080, p: -3.2, z: +0.018, shk: 0.0, nod: 0.9 },  // 10. Diagonal Storytelling Sweep
          { y: +6,  r: -0.084, p: +2.2, z: +0.022, shk: 0.0, nod: 1.0 },  // 11. Listener Focus Lock
          { y: -10, r: -0.042, p: +1.2, z: +0.002, shk: 3.6, nod: 0.6 },  // 12. Gentle Ponder Shake
          { y: +9,  r: -0.052, p: -6.5, z: +0.026, shk: 0.0, nod: 1.2 },  // 13. Bright Exclamation Lift
          { y: -8,  r: -0.074, p: +3.0, z: +0.008, shk: 0.0, nod: 1.05 }, // 14. Soft Closing Sway Left
          { y: +3,  r: +0.034, p: -1.2, z: +0.006, shk: 0.0, nod: 0.8 },  // 15. Relaxed Centered Breath
        ];
        if (!this.poseDeck || this.poseDeck.length === 0) {
          this.poseDeck = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14];
          for (let i = this.poseDeck.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [this.poseDeck[i], this.poseDeck[j]] = [this.poseDeck[j], this.poseDeck[i]];
          }
          if (this.poseDeck[this.poseDeck.length - 1] === this.poseMode) {
            [this.poseDeck[0], this.poseDeck[this.poseDeck.length - 1]] = [this.poseDeck[this.poseDeck.length - 1], this.poseDeck[0]];
          }
        }
        this.poseMode = this.poseDeck.pop();
        const g = gestures[this.poseMode];
        this.poseYaw = g.y + (Math.random() - 0.5) * 3.2;
        this.poseRoll = g.r + (Math.random() - 0.5) * 0.014;
        this.posePitch = g.p + (Math.random() - 0.5) * 1.8;
        this.poseLeanZ = g.z;
        this.gestureShake = g.shk;
        this.gestureNodMult = g.nod;
        this.nextPoseAt = this.time + 52 + Math.floor(Math.random() * 42);
      }

      // Conversational syllable emphasis nods (responsive & smoothly damped)
      if (voiceDelta > 0.036 && this.voiceEnergy > 0.24 && this.time > this.lastNodAt + 24) {
        this.nodVel += (1.55 + this.voiceEnergy * 1.2) * (this.gestureNodMult || 1.0);
        this.lastNodAt = this.time;
      }
      this.nodVel += -0.085 * this.nodOffset - 0.28 * this.nodVel;
      this.nodOffset = Math.max(-5.5, Math.min(8.0, this.nodOffset + this.nodVel));

      const shakeOsc = (this.gestureShake || 0) * Math.sin(this.time * 0.22);
      const laughBounce = this.isLaughing ? Math.sin(this.time * 0.38) * 3.2 : 0;
      const organicDriftX = Math.sin(this.time * 0.026) * 2.8 + Math.cos(this.time * 0.043) * 1.5 + shakeOsc;
      const organicDriftY = Math.sin(this.time * 0.032 + 1.1) * 2.0 + Math.cos(this.time * 0.052) * 1.0 + laughBounce;
      const organicDriftR = Math.sin(this.time * 0.022 + 0.5) * 0.020 + (this.isLaughing ? Math.cos(this.time * 0.25) * 0.025 : 0);

      this.targetYaw = this.poseYaw + organicDriftX;
      this.targetPitch = this.posePitch + this.nodOffset + organicDriftY;
      this.targetRoll = this.poseRoll + organicDriftR;
      this.targetLeanZ = this.poseLeanZ + this.voiceEnergy * 0.008;
      this.browLift += (Math.min(1, this.voiceEnergy * 0.78 + this.highEnergy * 0.35 + (this.isLaughing ? 0.22 : 0)) - this.browLift) * 0.18;
    } else if (this.state === "LISTENING") {
      this.wasSpeaking = false;
      this.nodVel += -0.08 * this.nodOffset - 0.32 * this.nodVel;
      this.nodOffset += this.nodVel;
      this.targetYaw = Math.sin(this.time * 0.016) * 4.2;
      this.targetPitch = -1.4 + Math.sin(this.time * 0.019) * 1.8;
      this.targetRoll = 0.048 + Math.sin(this.time * 0.014) * 0.016;
      this.targetLeanZ = 0.012;
      this.browLift += (0.24 - this.browLift) * 0.10;
    } else if (this.state === "PROCESSING") {
      this.wasSpeaking = false;
      this.nodVel += -0.08 * this.nodOffset - 0.32 * this.nodVel;
      this.nodOffset += this.nodVel;
      this.targetYaw = Math.sin(this.time * 0.028) * 5.2;
      this.targetPitch = -2.6 + Math.cos(this.time * 0.024) * 2.0;
      this.targetRoll = -0.044 + Math.sin(this.time * 0.018) * 0.012;
      this.targetLeanZ = -0.006;
      this.browLift += (0.16 - this.browLift) * 0.10;
    } else {
      this.wasSpeaking = false;
      this.nodVel += -0.08 * this.nodOffset - 0.32 * this.nodVel;
      this.nodOffset += this.nodVel;
      this.targetYaw = Math.sin(this.time * 0.012) * 3.6;
      this.targetPitch = Math.sin(this.time * 0.009) * 1.8;
      this.targetRoll = Math.sin(this.time * 0.010) * 0.020;
      this.targetLeanZ = 0;
      this.browLift += (0 - this.browLift) * 0.10;
    }

    // Critically damped 2nd-order spring physics -> expressive fluid ease-in/ease-out motion across 15 gestures
    const stepSpring = (val, vel, target, stiffness, damping) => {
      const accel = (target - val) * stiffness - vel * damping;
      const nextVel = vel + accel;
      return [val + nextVel, nextVel];
    };
    const kStiff = this.state === "SPEAKING" ? 0.032 : 0.018;
    const kDamp = this.state === "SPEAKING" ? 0.27 : 0.26;
    [this.yaw, this.yawVel] = stepSpring(this.yaw, this.yawVel, this.targetYaw, kStiff, kDamp);
    [this.pitch, this.pitchVel] = stepSpring(this.pitch, this.pitchVel, this.targetPitch, kStiff * 1.2, kDamp * 1.05);
    [this.roll, this.rollVel] = stepSpring(this.roll, this.rollVel, this.targetRoll, kStiff * 0.92, kDamp);
    [this.leanZ, this.leanZVel] = stepSpring(this.leanZ || 0, this.leanZVel || 0, this.targetLeanZ || 0, 0.024, 0.25);

    // Sympathetic Torso Follow-Through + Subtle Hair Sway Secondary Inertia (locked shoulder-neck coupling)
    const breathLift = Math.sin(this.time * 0.024) * 2.0 + this.lowEnergy * 1.5;
    this.torsoX += (this.yaw * 0.22 - this.torsoX) * 0.12;
    this.torsoY += ((breathLift + this.pitch * 0.18) - this.torsoY) * 0.12;
    this.torsoRoll += (this.roll * 0.38 - this.torsoRoll) * 0.12;
    this.hairSwayX += (-this.yawVel * 0.72 - this.hairSwayX) * 0.14;
    this.headTurnSkew = 1.0;

    // Natural Human Blinking with occasional realistic Double-Blink
    if (!this.isBlinking && this.time >= this.nextBlinkAt) {
      this.isBlinking = true;
      this.blinkPhase = 0;
    }
    if (this.isBlinking) {
      this.blinkPhase += 0.25;
      this.blinkProgress = Math.sin(Math.min(Math.PI, this.blinkPhase));
      if (this.blinkPhase >= Math.PI) {
        this.isBlinking = false;
        this.blinkProgress = 0;
        if (!this.doubleBlinkQueued && Math.random() < 0.20) {
          this.doubleBlinkQueued = true;
          this.nextBlinkAt = this.time + 7;
        } else {
          this.doubleBlinkQueued = false;
          this.nextBlinkAt = this.time + 130 + Math.floor(Math.random() * 175);
        }
      }
    }

    // Attentive Eye-Contact Lock when Speaking + Curious Micro-Saccades when Thinking
    if (this.time >= this.nextGazeAt) {
      if (this.state === "PROCESSING") {
        this.targetGazeX = (Math.random() < 0.5 ? -1 : 1) * (4.2 + Math.random() * 2.2);
        this.targetGazeY = -2.2 + (Math.random() - 0.5) * 1.6;
        this.nextGazeAt = this.time + 40 + Math.floor(Math.random() * 50);
      } else {
        const range = this.state === "SPEAKING" || this.state === "LISTENING" ? 2.6 : 5.5;
        this.targetGazeX = (Math.random() - 0.5) * range;
        this.targetGazeY = (Math.random() - 0.5) * (range * 0.45);
        this.nextGazeAt = this.time + 65 + Math.floor(Math.random() * 100);
      }
    }
    this.gazeX += (this.targetGazeX - this.gazeX) * 0.14;
    this.gazeY += (this.targetGazeY - this.gazeY) * 0.14;

    if (this.fftEl) {
      const hz =
        this.state === "SPEAKING"
          ? Math.round(115 + avg * 2.8)
          : this.state === "LISTENING"
          ? 88
          : 0;
      this.fftEl.textContent = `${String(hz).padStart(3, "0")} Hz`;
    }
    if (this.lipEl) {
      this.lipEl.textContent = `LIP ELASTICITY // ${Math.round(this.jawOpen * 100)}%`;
    }
  }

  draw5DBackdrop(ctx, cx, cy, headRadius, pal) {
    const auraR = headRadius * (1.45 + this.lowEnergy * 0.22);
    const grad = ctx.createRadialGradient(cx, cy - 6, headRadius * 0.2, cx, cy - 6, auraR);
    grad.addColorStop(0, `rgba(${pal.rgb}, ${0.26 + this.voiceEnergy * 0.18})`);
    grad.addColorStop(0.55, `rgba(${pal.rgb}, 0.08)`);
    grad.addColorStop(1, "transparent");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy - 6, auraR, 0, Math.PI * 2);
    ctx.fill();

    const numBars = 60;
    const ringR = headRadius * 1.12 + this.lowEnergy * 8;
    for (let i = 0; i < numBars; i++) {
      const a = (i / numBars) * Math.PI * 2 - Math.PI / 2;
      let amp = 4;
      if (this.analyser && this.state === "SPEAKING" && this.dataArray) {
        amp = 4 + (this.dataArray[i % 30] / 255) * 32;
      } else if (this.state === "SPEAKING" || this.state === "LISTENING") {
        amp = 4 + Math.abs(Math.sin(i * 0.45 + this.time * 0.22)) * (this.voiceEnergy * 30 + 4);
      }
      const x1 = cx + Math.cos(a) * ringR;
      const y1 = cy + Math.sin(a) * ringR;
      const x2 = cx + Math.cos(a) * (ringR + amp);
      const y2 = cy + Math.sin(a) * (ringR + amp);
      ctx.strokeStyle = i % 5 === 0 ? pal.accent : `rgba(${pal.rgb}, 0.42)`;
      ctx.lineWidth = i % 5 === 0 ? 2.0 : 1.2;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    }

    for (let r = 0; r < 2; r++) {
      const rx = headRadius * (1.36 + r * 0.16);
      const ry = headRadius * (0.34 + r * 0.06);
      const tilt = (r === 0 ? 0.24 : -0.22) + Math.sin(this.time * 0.008 + r) * 0.05;
      ctx.save();
      ctx.translate(cx, cy + 8);
      ctx.rotate(tilt);
      ctx.strokeStyle = `rgba(${pal.rgb}, ${r === 0 ? 0.26 : 0.14})`;
      ctx.lineWidth = r === 0 ? 1.4 : 1.0;
      ctx.setLineDash(r === 0 ? [14, 8] : [6, 10]);
      ctx.lineDashOffset = -this.time * (r === 0 ? 0.9 : -0.7);
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    this.particles.forEach((pt) => {
      pt.angle += pt.speed;
      const px = cx + Math.cos(pt.angle) * pt.dist + this.yaw * 0.35;
      const py = cy + pt.yOff * 0.65 + Math.sin(this.time * 0.025 + pt.phase) * 8;
      const depth = (Math.sin(pt.angle) + 1) * 0.5;
      ctx.fillStyle = this.state === "SPEAKING" && depth > 0.75 ? pal.accent : pal.glow;
      ctx.globalAlpha = 0.16 + depth * 0.38;
      ctx.beginPath();
      ctx.arc(px, py, pt.size * (0.7 + depth * 0.6), 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.globalAlpha = 1;
  }

  _initFaceWebGL() {
    this.glReady = false;
    this._buildFaceMeshGrid();

    const glCanvas = document.createElement("canvas");
    glCanvas.width = this.NAT_W;
    glCanvas.height = this.NAT_H;
    this.glCanvas = glCanvas;

    const gl =
      glCanvas.getContext("webgl", { alpha: true, antialias: true, premultipliedAlpha: true }) ||
      glCanvas.getContext("experimental-webgl", { alpha: true, antialias: true, premultipliedAlpha: true });
    if (!gl) return;

    const vsSrc = `
      attribute vec2 a_pos;
      attribute vec2 a_uv;
      uniform vec2 u_res;
      varying vec2 v_uv;
      void main() {
        vec2 clip = (a_pos / u_res) * 2.0 - 1.0;
        gl_Position = vec4(clip.x, -clip.y, 0.0, 1.0);
        v_uv = a_uv;
      }
    `;
    const fsSrc = `
      precision mediump float;
      uniform sampler2D u_tex;
      varying vec2 v_uv;
      void main() {
        gl_FragColor = texture2D(u_tex, v_uv);
      }
    `;

    const compile = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
        gl.deleteShader(s);
        return null;
      }
      return s;
    };

    const vs = compile(gl.VERTEX_SHADER, vsSrc);
    const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
    if (!vs || !fs) return;

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;

    gl.useProgram(prog);
    this.gl = gl;
    this.glProg = prog;
    this.glPosLoc = gl.getAttribLocation(prog, "a_pos");
    this.glUvLoc = gl.getAttribLocation(prog, "a_uv");
    this.glResLoc = gl.getUniformLocation(prog, "u_res");

    this.glPosBuf = gl.createBuffer();
    this.glUvBuf = gl.createBuffer();
    this.glIdxBuf = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.glIdxBuf);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, this.meshIndices, gl.STATIC_DRAW);

    this.glTex = gl.createTexture();
    this.glTexUploaded = false;
    gl.bindTexture(gl.TEXTURE_2D, this.glTex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

    this.glReady = true;
    if (this.isHeadLoaded) {
      this._uploadHeadTexture();
    }
  }

  _uploadHeadTexture() {
    if (!this.glReady || !this.isHeadLoaded) return;
    const gl = this.gl;
    gl.bindTexture(gl.TEXTURE_2D, this.glTex);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.imgFull);
    this.glTexUploaded = true;
  }

  _buildFaceMeshGrid() {
    // Non-uniform 2D grid covering full 1024x1024 head with dense perioral + cervical neck + 2.5D face triangulation
    const xs = [
      0, 180, 260, 320, 372, 412, 430, 447,
      459, 472, 485, 498, 511.5, 525, 538, 551, 564, 576,
      593, 612, 652, 704, 764, 844, 1024,
    ];
    // Y rows with duplicated seam row at mouthSplitY (565.0) + smooth cervical neck spline rows (604..678)
    const ys = [
      0, 230, 320, 395, 445, 486, 514, 532, 546, 555, 560, 563,
      565.0, // upperSeamIdx
      565.0, // lowerSeamIdx
      568, 574, 586, 604, 618, 634, 650, 666, 686, 725, 785, 890, 1024,
    ];
    this.meshXs = xs;
    this.meshYs = ys;
    this.upperSeamIdx = ys.indexOf(565.0);
    this.lowerSeamIdx = ys.lastIndexOf(565.0);
    this.leftCornerCol = xs.indexOf(447);
    this.rightCornerCol = xs.indexOf(576);

    const nx = xs.length;
    const ny = ys.length;
    const vertCount = nx * ny;
    this.meshPos = new Float32Array(vertCount * 2);
    this.meshUv = new Float32Array(vertCount * 2);

    const idxList = [];
    for (let r = 0; r < ny - 1; r++) {
      for (let c = 0; c < nx - 1; c++) {
        // Leave aperture triangles open between upperSeamIdx and lowerSeamIdx ONLY across the mouth corners [447..576]
        if (r === this.upperSeamIdx && c >= this.leftCornerCol && c < this.rightCornerCol) {
          continue;
        }
        const i00 = r * nx + c;
        const i10 = r * nx + (c + 1);
        const i01 = (r + 1) * nx + c;
        const i11 = (r + 1) * nx + (c + 1);
        idxList.push(i00, i10, i01, i10, i11, i01);
      }
    }
    this.meshIndices = new Uint16Array(idxList);
  }

  _computeHeadRig() {
    const relRoll = Math.max(-0.088, Math.min(0.088, (this.roll || 0) - (this.torsoRoll || 0)));
    const rawYaw = this.yaw || 0;
    const rawPitch = this.pitch || 0;
    return {
      relRoll,
      swayX: Math.max(-8.5, Math.min(8.5, rawYaw * 0.34)),
      nodY: Math.max(-10.5, Math.min(11.5, rawPitch * 0.88)),
      faceTurnX: Math.max(-14.0, Math.min(14.0, rawYaw * 0.72)),
      faceTurnY: -Math.abs(rawYaw) * 0.06,
      browShiftY: -(this.browLift || 0) * 3.6,
      hairLag: Math.max(-8.5, Math.min(8.5, (this.hairSwayX || 0) * 0.62)),
    };
  }

  _deformHeadPoint(x, y, rig) {
    if (!rig) return [x, y];
    const smoothstep = (t) => {
      const c = Math.max(0, Math.min(1, t));
      return c * c * (3 - 2 * c);
    };

    // Neck & collar socket [408..616] anchors smoothly onto torso collar at y >= 662; outer hair drapes freely over shoulders
    const absFromCenter = Math.abs(x - 512);
    const neckMask =
      absFromCenter <= 104
        ? 1.0
        : absFromCenter >= 154
        ? 0.0
        : 1.0 - smoothstep((absFromCenter - 104) / (154 - 104));

    const vNeck =
      y <= 604
        ? 1.0
        : y >= 662
        ? 0.0
        : 1.0 - smoothstep((y - 604) / (662 - 604));

    const vHair =
      y <= 604
        ? 1.0
        : 1.0 - 0.34 * smoothstep((y - 604) / (785 - 604));

    const rigW = neckMask * vNeck + (1.0 - neckMask) * vHair;

    // 1. Cervical-locked head roll, lateral bend & nod around C1/C2 axis (512, 616)
    const lx = x - 512;
    const ly = y - 616;
    const ang = rig.relRoll * rigW;
    const cosA = Math.cos(ang);
    const sinA = Math.sin(ang);
    let rx = 512 + lx * cosA - ly * sinA + rig.swayX * rigW;
    let ry = 616 + lx * sinA + ly * cosA + rig.nodY * rigW;

    // 2. 2.5D Facial Turn Parallax inside head contour (head visibly turns left/right without detaching neck!)
    const uOval = Math.hypot((x - 512) / 172, (y - 432) / 192);
    if (uOval < 1.0) {
      const fMask = Math.pow(0.5 + 0.5 * Math.cos(uOval * Math.PI), 0.78);
      rx += rig.faceTurnX * fMask;
      ry += rig.faceTurnY * fMask;
    }

    // 3. Subtle Expressive Eyebrow Micro-Lift
    const uBrow = Math.hypot((x - 512) / 145, (y - 342) / 42);
    if (uBrow < 1.0) {
      const bMask = 0.5 + 0.5 * Math.cos(uBrow * Math.PI);
      ry += rig.browShiftY * bMask;
    }

    // 4. Secondary shoulder-length hair tail sway (strictly outside neck/collar!)
    if (absFromCenter > 112 && y > 490) {
      const sideW = smoothstep((absFromCenter - 112) / (190 - 112));
      const tailW = smoothstep((y - 490) / (770 - 490));
      rx += rig.hairLag * sideW * tailW;
    }

    return [rx, ry];
  }

  _computeMouthShape(rig) {
    const mxC = this.L.mouthCenterX; // 511.5
    const halfMouthW = (this.L.mouthRightX - this.L.mouthLeftX) * 0.5; // 64.5px
    const splitY = 565.0;
    const chinY = this.L.chinPlateY; // 604
    const open = this.jawOpen;
    // Fluid, natural 4-way female 2D muscle kinematics in 1024x1024 space:
    // - Clear polite conversational vertical aperture (~12-22px in 1024px space -> ~7-12 CSS px, never gaping)
    // - Noticeable horizontal elastic rounding on 'O/U' (0.87x) & warm corner spread on 'E/I' (1.10x)
    const openGate = Math.min(1, open / 0.18);
    const stretch = this.lipStretch * openGate;
    const shiftX = this.lipShiftX * openGate;
    const smile = Math.max(0, Math.min(1, this.smileAmount || 0));

    // Smile gently widens corners outward (+6.8%) even between words, plus vowel stretch
    const widthScale = 1.0 + smile * 0.068 + (stretch >= 0 ? stretch * 0.12 : stretch * 0.14);
    const upperLiftPx = this.upperLipLift * 6.2;
    const lowerDropPx = open * 21.5;
    const chinDropPx = open * 9.0;
    const cornerLiftY = (stretch > 0 ? -stretch * 3.4 : -stretch * 1.6) - open * 1.2;

    const smoothstep = (t) => {
      const c = Math.max(0, Math.min(1, t));
      return c * c * (3 - 2 * c);
    };

    // Keep perioral warp strictly inside r = 92px (well inside face contour, zero outer cheek/jaw/hair pulling!)
    const windowX = (x, radius = 92) => {
      const u = Math.abs((x - mxC) / radius);
      if (u >= 1.0) return 0;
      return 0.5 + 0.5 * Math.cos(u * Math.PI);
    };

    const lipBell = (x) => {
      const u = Math.abs((x - mxC) / halfMouthW);
      if (u >= 1.0) return 0;
      return Math.pow(Math.cos(u * Math.PI * 0.5), 1.45);
    };

    const cornerEnv = (x) => {
      const u = Math.abs((x - mxC) / (halfMouthW * 1.32));
      if (u >= 1.0) return 0;
      return Math.pow(Math.cos(u * Math.PI * 0.5), 1.5);
    };

    // Zygomaticus smile corner bell: zero at center cupid's bow, peaks smoothly at corners [447, 576] -> curved warm smile!
    const smileCornerBell = (x) => {
      const u = Math.abs((x - mxC) / halfMouthW);
      if (u >= 1.45) return 0;
      const arc = Math.sin(Math.min(Math.PI, u * Math.PI * 0.72));
      return Math.pow(Math.max(0, arc), 1.35);
    };

    const warpX = (x, y) => {
      let envY = 0;
      if (y > 480 && y <= splitY) {
        envY = smoothstep((y - 480) / (splitY - 480));
      } else if (y > splitY && y < 650) {
        envY = 1.0 - smoothstep((y - splitY) / (650 - splitY)) * 0.94;
      }
      const wX = windowX(x, 90);
      return x + ((x - mxC) * (widthScale - 1.0) + shiftX) * wX * envY;
    };

    const seamSourceY = (x) => {
      const u = (x - mxC) / halfMouthW;
      if (Math.abs(u) >= 1.0) return splitY - 1.0;
      return splitY + 0.8 * Math.cos(u * Math.PI * 0.5) - (u * u) * 1.2;
    };

    const smileLiftAt = (x) => -5.4 * smile * smileCornerBell(x);
    const deltaUpperAt = (x) => -upperLiftPx * lipBell(x) + cornerLiftY * cornerEnv(x) + smileLiftAt(x);
    const deltaLowerAt = (x) => lowerDropPx * lipBell(x) + cornerLiftY * cornerEnv(x) + smileLiftAt(x);

    const upperLipY = (x) => seamSourceY(x) + deltaUpperAt(x);
    const lowerLipY = (x) => seamSourceY(x) + deltaLowerAt(x);

    const destPoint = (sx, sy, rowIdx) => {
      const dx = warpX(sx, sy);
      const b = lipBell(sx);
      let dy = sy;

      // Pure additive delta displacement -> 0 above brow & 0 at torso collar seam (y >= 662)
      if (sy <= splitY && rowIdx <= this.upperSeamIdx) {
        if (sy > 492) {
          const tY = smoothstep((sy - 492) / (splitY - 492));
          dy = sy + tY * deltaUpperAt(sx);
        }
      } else {
        const dLow = deltaLowerAt(sx);
        const dChin = chinDropPx * windowX(sx, 92);
        if (sy <= chinY) {
          const tC = smoothstep((sy - splitY) / (chinY - splitY));
          dy = sy + dLow * (1.0 - tC) + dChin * tC;
        } else if (sy <= 638) {
          dy = sy + dChin;
        } else if (sy < 662) {
          const tNeck = 1.0 - smoothstep((sy - 638) / (662 - 638));
          dy = sy + dChin * tNeck;
        }
      }

      // Gently pull seam row UV onto natural coral lip rim (off the dark central crease) when mouth parts
      let uvY = sy;
      if (b > 0.02 && open > 0.04) {
        const trim = 1.8 * smoothstep((open - 0.03) / 0.22) * b;
        if (rowIdx === this.upperSeamIdx) uvY = sy - trim;
        else if (rowIdx === this.lowerSeamIdx) uvY = sy + trim;
      }

      const [fx, fy] = this._deformHeadPoint(dx, dy, rig);
      return [fx, fy, sx / this.NAT_W, uvY / this.NAT_H];
    };

    const rigPoint = (x, y) => this._deformHeadPoint(x, y, rig);
    return { mxC, halfMouthW, warpX, upperLipY, lowerLipY, destPoint, rigPoint };
  }

  _renderWebGLFaceMesh(shape) {
    if (!this.glReady || !this.glTexUploaded) return false;
    const xs = this.meshXs;
    const ys = this.meshYs;
    const nx = xs.length;
    const ny = ys.length;
    const pos = this.meshPos;
    const uv = this.meshUv;

    let ptr = 0;
    for (let r = 0; r < ny; r++) {
      const sy = ys[r];
      for (let c = 0; c < nx; c++) {
        const [dx, dy, u, v] = shape.destPoint(xs[c], sy, r);
        pos[ptr] = dx;
        pos[ptr + 1] = dy;
        uv[ptr] = u;
        uv[ptr + 1] = v;
        ptr += 2;
      }
    }

    const gl = this.gl;
    gl.viewport(0, 0, this.NAT_W, this.NAT_H);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.disable(gl.BLEND);

    gl.useProgram(this.glProg);
    gl.uniform2f(this.glResLoc, this.NAT_W, this.NAT_H);

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.glTex);

    gl.bindBuffer(gl.ARRAY_BUFFER, this.glPosBuf);
    gl.bufferData(gl.ARRAY_BUFFER, pos, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(this.glPosLoc);
    gl.vertexAttribPointer(this.glPosLoc, 2, gl.FLOAT, false, 0, 0);

    gl.bindBuffer(gl.ARRAY_BUFFER, this.glUvBuf);
    gl.bufferData(gl.ARRAY_BUFFER, uv, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(this.glUvLoc);
    gl.vertexAttribPointer(this.glUvLoc, 2, gl.FLOAT, false, 0, 0);

    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.glIdxBuf);
    gl.drawElements(gl.TRIANGLES, this.meshIndices.length, gl.UNSIGNED_SHORT, 0);
    return true;
  }

  /**
   * True GPU WebGL 2D Deformable Triangle Mesh + 3D Shaded Oral Cavity (1024 x 1024 Native Space).
   * Anchors cervical neck seam cleanly to torso while deforming skull, face turn, lips, and mandible continuously.
   */
  drawElasticFaceAndMouth(ctx, pal, rig) {
    const W = this.NAT_W;
    const H = this.NAT_H;

    if (!this.glReady || !this.glTexUploaded) {
      ctx.drawImage(this.imgFull, 0, 0, W, H);
      return;
    }

    const shape = this._computeMouthShape(rig);
    const { mxC, warpX, upperLipY, lowerLipY, rigPoint } = shape;
    const splitY = this.L.mouthSplitY;
    const yTopC = upperLipY(mxC);
    const yBotC = lowerLipY(mxC);
    const mouthGapCenter = yBotC - yTopC;

    // 1. Render 3D Shaded Oral Cavity tucked seamlessly behind the parted WebGL lip aperture
    if (mouthGapCenter > 0.7) {
      const xLeftCorner = this.L.mouthLeftX + 1.5;
      const xRightCorner = this.L.mouthRightX - 1.5;
      const [mCxR, mTopR] = rigPoint(mxC, yTopC);
      const [, mBotR] = rigPoint(mxC, yBotC);
      const [dLeftX] = rigPoint(warpX(xLeftCorner, splitY), splitY);
      const [dRightX] = rigPoint(warpX(xRightCorner, splitY), splitY);

      ctx.save();
      ctx.beginPath();
      const steps = 28;
      for (let i = 0; i <= steps; i++) {
        const sx = xLeftCorner + (i / steps) * (xRightCorner - xLeftCorner);
        const [rx, ry] = rigPoint(warpX(sx, splitY), upperLipY(sx) - 0.8);
        if (i === 0) ctx.moveTo(rx, ry);
        else ctx.lineTo(rx, ry);
      }
      for (let i = steps; i >= 0; i--) {
        const sx = xLeftCorner + (i / steps) * (xRightCorner - xLeftCorner);
        const [rx, ry] = rigPoint(warpX(sx, splitY), lowerLipY(sx) + 0.8);
        ctx.lineTo(rx, ry);
      }
      ctx.closePath();

      const cavGrad = ctx.createLinearGradient(mCxR, mTopR, mCxR, mBotR);
      cavGrad.addColorStop(0, "#140609");
      cavGrad.addColorStop(0.5, "#2b1116");
      cavGrad.addColorStop(1, "#18080b");
      ctx.fillStyle = cavGrad;
      ctx.fill();
      ctx.clip();

      // Natural Warm Rose Tongue Contour inside lower oral floor
      if (mouthGapCenter > 4.2) {
        const tongueW = Math.abs(dRightX - dLeftX) * 0.56;
        const tonguePeakY = mBotR - mouthGapCenter * (0.26 + this.tongueLift * 0.26);
        const tGrad = ctx.createRadialGradient(mCxR, tonguePeakY + 4, 2, mCxR, mBotR + 4, tongueW * 0.7);
        tGrad.addColorStop(0, "#9b5960");
        tGrad.addColorStop(0.6, "#69343a");
        tGrad.addColorStop(1, "#2a1114");
        ctx.fillStyle = tGrad;
        ctx.beginPath();
        ctx.ellipse(mCxR, mBotR + 2, tongueW * 0.5, Math.max(3, mBotR - tonguePeakY + 2), rig?.relRoll || 0, Math.PI, Math.PI * 2);
        ctx.fill();
      }

      // Delicate Recessed Natural Pearlescent Upper Teeth Arch
      if (mouthGapCenter > 2.8) {
        const teethH = Math.min(5.2, mouthGapCenter * 0.30);
        const teethW = Math.abs(dRightX - dLeftX) * 0.66;
        const tx0 = mCxR - teethW / 2;
        const tArchGrad = ctx.createLinearGradient(tx0, mTopR, tx0 + teethW, mTopR);
        tArchGrad.addColorStop(0, "#b8b0ab");
        tArchGrad.addColorStop(0.25, "#e6e0dc");
        tArchGrad.addColorStop(0.5, "#f5f1ee");
        tArchGrad.addColorStop(0.75, "#e6e0dc");
        tArchGrad.addColorStop(1, "#b8b0ab");
        ctx.fillStyle = tArchGrad;

        ctx.beginPath();
        ctx.moveTo(tx0, mTopR - 2);
        ctx.lineTo(tx0 + teethW, mTopR - 2);
        ctx.lineTo(tx0 + teethW, mTopR + teethH * 0.45);
        ctx.quadraticCurveTo(mCxR, mTopR + teethH + 1.2, tx0, mTopR + teethH * 0.45);
        ctx.closePath();
        ctx.fill();
      }

      // Delicate Recessed Lower Teeth Edge on wider vowels ('AA')
      if (mouthGapCenter > 13.5) {
        const lTeethH = Math.min(3.2, (mouthGapCenter - 13.0) * 0.35);
        const lTeethW = Math.abs(dRightX - dLeftX) * 0.56;
        ctx.fillStyle = "rgba(222, 214, 210, 0.72)";
        ctx.beginPath();
        ctx.ellipse(mCxR, mBotR + 0.5, lTeethW * 0.5, lTeethH, rig?.relRoll || 0, Math.PI, Math.PI * 2);
        ctx.fill();
      }

      // Soft warm inner-lip cast shadow fading over upper teeth (eliminates harsh black cutout line!)
      const lipShadow = ctx.createLinearGradient(mCxR, mTopR - 1.5, mCxR, mTopR + 4.0);
      lipShadow.addColorStop(0, "rgba(44, 17, 22, 0.78)");
      lipShadow.addColorStop(1, "rgba(44, 17, 22, 0)");
      ctx.fillStyle = lipShadow;
      ctx.fillRect(Math.min(dLeftX, dRightX) - 4, mTopR - 3, Math.abs(dRightX - dLeftX) + 8, 9);
      ctx.restore();
    }

    // 2. Render Continuous 2D Deformable Face + Cervical Triangle Mesh via GPU WebGL
    if (this._renderWebGLFaceMesh(shape)) {
      ctx.drawImage(this.glCanvas, 0, 0, W, H);
    } else {
      ctx.drawImage(this.imgFull, 0, 0, W, H);
    }

    // 3. Subtle Soft Natural Lip-Gloss Highlight along Lower Lip Cushion
    if (mouthGapCenter > 1.2) {
      const xLeftCorner = this.L.mouthLeftX;
      const xRightCorner = this.L.mouthRightX;
      ctx.save();
      ctx.strokeStyle = `rgba(255, 224, 220, ${0.14 + this.jawOpen * 0.18})`;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      for (let i = 5; i <= 19; i++) {
        const sx = xLeftCorner + (i / 24) * (xRightCorner - xLeftCorner);
        const [rx, ry] = rigPoint(warpX(sx, splitY), lowerLipY(sx) + 3.0);
        if (i === 5) ctx.moveTo(rx, ry);
        else ctx.lineTo(rx, ry);
      }
      ctx.stroke();
      ctx.restore();
    }
  }

  drawLivingOpticalEyesAndVents(ctx, pal, rig) {
    const rollAng = rig ? rig.relRoll : 0;
    // Living Female Optical Eyes + Subtle Gaze Shimmer + Natural Skin-Tone Eyelid Blinks
    [this.L.eyeL, this.L.eyeR].forEach(([rawEx, rawEy], idx) => {
      const [ex, ey] = rig ? this._deformHeadPoint(rawEx, rawEy, rig) : [rawEx, rawEy];
      const side = idx === 0 ? -1 : 1;
      // Eye-contact fixation: eyes counter-track head turns gently so gaze stays connected with viewer
      const gazeLockX = -this.yaw * 0.12;
      const gazeLockY = -this.pitch * 0.08;
      const gx = ex + this.gazeX + gazeLockX;
      const gy = ey + this.gazeY + gazeLockY;

      const eyeVis = Math.max(0, 1 - this.blinkProgress * 1.45);
      if (eyeVis > 0.02) {
        ctx.save();
        ctx.globalCompositeOperation = "lighter";
        ctx.globalAlpha = eyeVis;
        const glowBoost =
          this.state === "SPEAKING"
            ? 0.24 + this.voiceEnergy * 0.24
            : this.state === "PROCESSING"
            ? 0.34 + Math.abs(Math.sin(this.time * 0.22)) * 0.22
            : this.state === "LISTENING"
            ? 0.22
            : 0.10;

        const irisGrad = ctx.createRadialGradient(gx, gy, 2, gx, gy, this.L.irisR * 1.35);
        irisGrad.addColorStop(0, `rgba(255, 255, 255, ${glowBoost * 0.35})`);
        irisGrad.addColorStop(0.5, `rgba(${pal.rgb}, ${glowBoost * 0.48})`);
        irisGrad.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = irisGrad;
        ctx.beginPath();
        ctx.arc(gx, gy, this.L.irisR * 1.35, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = "rgba(255, 255, 255, 0.72)";
        ctx.beginPath();
        ctx.arc(gx - 4.5, gy - 4.5, 2.6, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // Subtle Duchenne smiling lower-eyelid warmth when smiling & speaking
      const eyeSmile = Math.max(0, Math.min(1, ((this.smileAmount || 0) - 0.22) * 1.2));
      if (eyeSmile > 0.05 && this.blinkProgress <= 0.15) {
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(ex, ey, this.L.eyeRx * 0.96, this.L.eyeRy * 1.02, side * 0.03 + rollAng, 0, Math.PI * 2);
        ctx.clip();
        const liftPx = 2.6 * eyeSmile;
        const smGrad = ctx.createLinearGradient(ex, ey + this.L.eyeRy - liftPx - 2, ex, ey + this.L.eyeRy + 2);
        smGrad.addColorStop(0, "rgba(216, 184, 168, 0)");
        smGrad.addColorStop(0.6, "rgba(216, 184, 168, 0.55)");
        smGrad.addColorStop(1, "rgba(182, 144, 126, 0.85)");
        ctx.fillStyle = smGrad;
        ctx.fillRect(ex - this.L.eyeRx, ey + this.L.eyeRy - liftPx - 2, this.L.eyeRx * 2, liftPx + 6);
        ctx.restore();
      }

      if (this.blinkProgress > 0.04) {
        const lidRx = 34;
        const lidRy = 14.5;
        ctx.save();
        ctx.translate(ex, ey - 2.0);
        ctx.rotate(side * 0.03 + rollAng);
        ctx.beginPath();
        ctx.ellipse(0, 0, lidRx, lidRy, 0, 0, Math.PI * 2);
        ctx.clip();

        // Opaque warm skin tone eyelid matched to nora_head_v4 socket (zero iris bleed-through)
        const spanH = lidRy * 2.05;
        const upperShut = spanH * 0.90 * this.blinkProgress;
        const lowerShut = spanH * 0.10 * this.blinkProgress;
        const lidGrad = ctx.createLinearGradient(0, -lidRy, 0, lidRy);
        lidGrad.addColorStop(0, "#b48a7a");
        lidGrad.addColorStop(0.6, "#9e7364");
        lidGrad.addColorStop(1, "#795449");
        ctx.fillStyle = lidGrad;
        ctx.fillRect(-lidRx - 4, -lidRy - 4, lidRx * 2 + 8, upperShut + 4);
        ctx.fillRect(-lidRx - 4, lidRy - lowerShut, lidRx * 2 + 8, lowerShut + 4);

        const lashY = -lidRy + upperShut;
        ctx.strokeStyle = "rgba(35, 23, 21, 0.86)";
        ctx.lineWidth = 2.0;
        ctx.beginPath();
        ctx.moveTo(-lidRx + 2, lashY - 2.2);
        ctx.quadraticCurveTo(0, lashY + 3.8, lidRx - 2, lashY - 2.0);
        ctx.stroke();
        ctx.restore();
      }
    });

    // Subtle Warm Rose Cheek Flush synced softly with smile intensity
    const cheekWarmth = Math.max(0, (this.smileAmount || 0) - 0.18) * 0.14;
    if (cheekWarmth > 0.01) {
      ctx.save();
      [
        [395, 488],
        [629, 488],
      ].forEach(([rawCx, rawCy]) => {
        const [cxK, cyK] = rig ? this._deformHeadPoint(rawCx, rawCy, rig) : [rawCx, rawCy];
        const bg = ctx.createRadialGradient(cxK, cyK, 4, cxK, cyK, 48);
        bg.addColorStop(0, `rgba(235, 130, 128, ${cheekWarmth})`);
        bg.addColorStop(1, "rgba(235, 130, 128, 0)");
        ctx.fillStyle = bg;
        ctx.beginPath();
        ctx.ellipse(cxK, cyK, 48, 32, rollAng, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.restore();
    }
  }

  drawTorsoCoreGlow(ctx, pal) {
    const ventAlpha =
      this.state === "SPEAKING"
        ? 0.25 + this.voiceEnergy * 0.52
        : this.state === "PROCESSING"
        ? 0.32 + Math.abs(Math.sin(this.time * 0.22)) * 0.35
        : this.state === "LISTENING"
        ? 0.22
        : 0.08;
    const [cxC, cyC, rxC, ryC] = this.L.neckCore;
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    const cg = ctx.createRadialGradient(cxC, cyC, 6, cxC, cyC, Math.max(rxC, ryC) * 1.35);
    cg.addColorStop(0, `rgba(${pal.rgb}, ${ventAlpha * 0.7})`);
    cg.addColorStop(0.55, `rgba(${pal.rgb}, ${ventAlpha * 0.25})`);
    cg.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = cg;
    ctx.beginPath();
    ctx.ellipse(cxC, cyC, rxC * 1.35, ryC * 1.2, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  drawForegroundVoiceWaves(ctx, cx, mouthScreenY, headH, pal) {
    if (this.state !== "SPEAKING" || this.jawOpen < 0.08) return;
    for (let w = 0; w < 3; w++) {
      const ph = (this.time * 0.042 + w / 3) % 1;
      ctx.strokeStyle = `rgba(${pal.rgb}, ${(1 - ph) * 0.36 * this.jawOpen})`;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.ellipse(
        cx + this.yaw * 0.8,
        mouthScreenY,
        headH * (0.13 + ph * 0.38),
        headH * (0.04 + ph * 0.13),
        0,
        0.1 * Math.PI,
        0.9 * Math.PI
      );
      ctx.stroke();
    }
  }

  animate() {
    const ctx = this.ctx;
    const W = this.canvas.width;
    const H = this.canvas.height;
    ctx.clearRect(0, 0, W, H);
    this.time += 1;

    this.updateMotion();
    const pal = this.getPalette();

    const cx = W / 2;
    const cy = H / 2 - 6;

    const isPortrait = W < H * 0.92;
    const scale = isPortrait
      ? Math.min((H * 0.74) / this.NAT_H, (W * 1.18) / this.NAT_W)
      : (H * 0.96) / this.NAT_H;
    const drawW = this.NAT_W * scale;
    const drawH = this.NAT_H * scale;
    const haloCenterY = isPortrait ? H - drawH * 0.62 : H * 0.34;
    const headRadius = drawH * 0.35;

    // Layer 1: 5D Spatial Backdrop & Radial Spectrum Halo behind head & shoulders
    this.draw5DBackdrop(ctx, cx, haloCenterY, headRadius, pal);

    // Layer 2A: Grounded Breathing Torso + Unified Child-Locked Cervical Head Rig
    const breatheTorso = (1 + Math.sin(this.time * 0.026) * 0.004 + this.lowEnergy * 0.008) * (1 + (this.leanZ || 0) * 0.45);
    const torsoScale = scale * breatheTorso;
    const relLeanScale = 1 + (this.leanZ || 0) * 0.55;
    const rig = this._computeHeadRig();

    ctx.save();
    ctx.translate(cx + this.torsoX, H + this.torsoY);
    ctx.rotate(this.torsoRoll);
    ctx.scale(torsoScale, torsoScale);
    ctx.translate(-this.NAT_W / 2, -this.NAT_H);

    if (this.isTorsoLoaded) {
      ctx.drawImage(this.imgTorso, 0, 0, this.NAT_W, this.NAT_H);
      this.drawTorsoCoreGlow(ctx, pal);
    }

    // Layer 2B: Head drawn INSIDE Torso coordinate frame, centered on collar anchor (512, 668) so neck never disconnects!
    if (!this.isHeadLoaded) {
      ctx.restore();
      ctx.fillStyle = pal.glow;
      ctx.font = "15px 'Share Tech Mono', monospace";
      ctx.textAlign = "center";
      ctx.fillText("INITIALIZING N.O.R.A. ELASTIC 5D ANDROID MATRIX...", cx, cy);
      ctx.textAlign = "start";
    } else {
      ctx.save();
      ctx.translate(512, 668);
      ctx.scale(relLeanScale, relLeanScale);
      ctx.translate(-512, -668);

      this.drawElasticFaceAndMouth(ctx, pal, rig);
      this.drawLivingOpticalEyesAndVents(ctx, pal, rig);
      ctx.restore();
      ctx.restore();

      // Layer 3: Foreground 5D Vocal Sound Waves aligned to exact deformed mouth coordinates
      const [mNatX, mNatY] = this._deformHeadPoint(this.L.mouthCenterX, this.L.mouthSplitY, rig);
      const lx = (512 + (mNatX - 512) * relLeanScale - this.NAT_W / 2) * torsoScale;
      const ly = (668 + (mNatY - 668) * relLeanScale - this.NAT_H) * torsoScale;
      const mouthScreenX = cx + this.torsoX + Math.cos(this.torsoRoll) * lx - Math.sin(this.torsoRoll) * ly;
      const mouthScreenY = H + this.torsoY + Math.sin(this.torsoRoll) * lx + Math.cos(this.torsoRoll) * ly;
      this.drawForegroundVoiceWaves(ctx, mouthScreenX - this.yaw * 0.8, mouthScreenY, drawH * 0.65, pal);
    }

    requestAnimationFrame(this.animate);
  }
}

window.arcHUD = new NoraAndroid5DHUD("arc-canvas");

/**
 * J.A.R.V.I.S. Mark VII Main Controller (v2.2)
 * Features:
 * 1. Automatic 0% -> 100% Initialization on page load (no click required when launched from start_jarvis.bat!)
 * 2. Smooth Auto-Recovery for Edge/Chrome SpeechRecognition 'network' socket timeouts
 * 3. Copyable Diagnostic & Error Log Console
 */
(() => {
  const state = {
    bootStarted: false,
    isListening: false,
    autoListen: false,
    isSpeaking: false,
    isProcessing: false,
    speechCooldownUntil: 0,
    recognition: null,
    micPausedForTTS: false,
    networkRetryCount: 0,
    currentAudio: null,
    speakToken: 0,
    autoCloseVisualOnSpeechEnd: false,
    openedExternalSourceUrl: "",
    timers: [],
    selectedVoice: "en-US-EmmaMultilingualNeural",
    userTitle: "",
    frontendLogs: [],
    conversationTranscript: [],
    lastUserMessage: "",
    rawTranscriptVisible: false,
    lastSttMeta: {
      confidence: 0,
      alternatives: [],
      debounceMs: 120,
      speechFinishedAt: 0,
    },
    errorCount: 0,
    transcriptDebounceTimer: null,
    pendingTranscript: "",
    pendingWelcomeText: "",
    tiktokStatus: "offline",
    tiktokQueue: [],
    tiktokSource: null,
    tiktokAutoReply: true,
    pendingPageReload: false,
  };

  // DOM Elements
  const bootOverlay = document.getElementById("boot-overlay");
  const btnInitHud = document.getElementById("btn-init-hud");
  const bootStageLabel = document.getElementById("boot-stage-label");
  const bootPercentNum = document.getElementById("boot-percent-num");
  const bootBarFill = document.getElementById("boot-bar-fill");
  const bootChecklist = document.getElementById("boot-checklist");

  const btnMic = document.getElementById("btn-mic");
  const btnMicLabel = document.getElementById("btn-mic-label");
  const micDot = document.getElementById("mic-dot");
  const btnContinuousWake = document.getElementById("btn-continuous-wake");
  const liveTranscriptText = document.getElementById("live-transcript-text");
  const commandForm = document.getElementById("command-form");
  const commandInput = document.getElementById("command-input");
  const btnStopSpeech = document.getElementById("btn-stop-speech");
  const commsLog = document.getElementById("comms-log");
  const btnCopyTranscript = document.getElementById("btn-copy-transcript");
  const btnRawTranscript = document.getElementById("btn-raw-transcript");
  const transcriptRawTextarea = document.getElementById("transcript-raw-textarea");
  const transcriptCopyBanner = document.getElementById("transcript-copy-banner");
  const timersContainer = document.getElementById("timers-container");

  const metaMicConf = document.getElementById("meta-mic-conf");
  const metaTurnLatency = document.getElementById("meta-turn-latency");

  // =========================================================================
  // 1. LIGHTWEIGHT FRONTEND EVENT LOGGER
  // =========================================================================
  function logEvent(level, category, message, data = null) {
    const ts = new Date().toLocaleTimeString("en-US", { hour12: false });
    state.frontendLogs.push({
      time: ts,
      level: String(level).toUpperCase(),
      category,
      message,
      data: data ? JSON.stringify(data) : "",
    });
    if (state.frontendLogs.length > 100) state.frontendLogs.shift();
  }

  function noteIssue(level, code, summary, meta = {}) {
    logEvent(level, code, summary, meta);
  }

  window.addEventListener("error", (e) => {
    logEvent("ERROR", "WINDOW_JS_ERROR", `${e.message} at ${e.filename}:${e.lineno}`);
  });

  window.addEventListener("unhandledrejection", (e) => {
    logEvent("ERROR", "UNHANDLED_PROMISE", String(e.reason));
  });

  // =========================================================================
  // 2. AUTOMATIC 0% -> 100% STARTUP INITIALIZATION SEQUENCE
  // =========================================================================
  const BOOT_MILESTONES = [
    { pct: 10,  label: "INITIALIZING ACOUSTIC & AUDIO ENGINE...",     log: "[10%] Web Audio API & Acoustic Telemetry online." },
    { pct: 28,  label: "CALIBRATING N.O.R.A. 5D ANDROID AVATAR...",   log: "[28%] 5D Cyan Android head & articulated jaw rigging locked." },
    { pct: 48,  label: "SYNCHRONIZING VOCAL SPECTRUM ANALYSER...",    log: "[48%] Formant frequency analyser bound to vocal output." },
    { pct: 68,  label: "ARMING DEEP COMPREHENSIVE KNOWLEDGE CORE...", log: "[68%] Multi-source news, encyclopedia & live market synthesis ready." },
    { pct: 86,  label: "WARMING N.O.R.A. NEURAL VOICE ENGINE...",     log: "[86%] Edge-TTS (en-GB-SoniaNeural) & Deep Neural Core ready." },
    { pct: 100, label: "N.O.R.A. INTERFACE ONLINE (100%)",            log: "[100%] All subsystems nominal. Launching N.O.R.A. interface." },
  ];

  async function runBootSequence0To100() {
    if (state.bootStarted) return;
    state.bootStarted = true;

    if (btnInitHud) {
      btnInitHud.disabled = true;
      btnInitHud.textContent = "[ INITIALIZING INTERFACE (0% → 100%)... ]";
    }
    if (bootChecklist) bootChecklist.innerHTML = "";
    try {
      window.jarvisSFX?.init();
    } catch (e) {
      // Browser may defer AudioContext resume until first gesture
    }

    let currentPct = 0;
    let milestoneIdx = 0;

    return new Promise((resolve) => {
      const timer = setInterval(() => {
        currentPct += 4;
        if (currentPct > 100) currentPct = 100;

        if (bootPercentNum) bootPercentNum.textContent = `${currentPct}%`;
        if (bootBarFill) bootBarFill.style.width = `${currentPct}%`;

        if (currentPct % 12 === 0) {
          try {
            window.jarvisSFX?.playTone(360 + currentPct * 9, 0.025, "sine", 0.03);
          } catch (e) {
            // ignore if audio still locked
          }
        }

        while (
          milestoneIdx < BOOT_MILESTONES.length &&
          currentPct >= BOOT_MILESTONES[milestoneIdx].pct
        ) {
          const m = BOOT_MILESTONES[milestoneIdx];
          if (bootStageLabel) bootStageLabel.textContent = m.label;
          if (bootChecklist) {
            const line = document.createElement("div");
            line.className = "boot-log-line ok";
            line.textContent = `+ ${m.log}`;
            bootChecklist.appendChild(line);
            bootChecklist.scrollTop = bootChecklist.scrollHeight;
          }
          milestoneIdx++;
        }

        if (currentPct >= 100) {
          clearInterval(timer);
          try {
            window.jarvisSFX?.bootSequence();
          } catch (e) {
            // ignore
          }
          setTimeout(resolve, 200);
        }
      }, 24);
    });
  }

  function dismissBootOverlay() {
    if (!bootOverlay) return;
    bootOverlay.classList.add("fade-out");
    setTimeout(() => {
      bootOverlay.style.display = "none";
    }, 650);
  }

  async function autoStartJarvis(forceManual = false) {
    if (forceManual && state.bootStarted) {
      dismissBootOverlay();
      return;
    }
    await runBootSequence0To100();
    dismissBootOverlay();

    try {
      const ctrl = new AbortController();
      setTimeout(() => ctrl.abort(), 2500);
      const cfgRes = await fetch("/api/config", { signal: ctrl.signal });
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        if (cfg.voice) state.selectedVoice = cfg.voice;
      }
    } catch (e) {}

    pollTelemetry();
    refreshWeather();

    try {
      const ttRes = await fetch("/api/tiktok/status");
      if (ttRes.ok) {
        const tt = await ttRes.json();
        if (tt && tt.status) state.tiktokStatus = tt.status;
      }
    } catch (e) {}

    const isHotReload = new URLSearchParams(window.location.search).has("hotreload");
    if (isHotReload) {
      try {
        window.history.replaceState({}, "", window.location.pathname);
      } catch (e) {}
    } else {
      fetch("/api/chat/reset", { method: "POST" }).catch(() => {});
    }

    const welcome = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice)
      ? "Halo, selamat bergabung ya. Aku Nora, senang banget bisa menemani dan ngobrol santai bareng kamu hari ini."
      : "Hello and welcome. I'm Nora, happy to chat and assist you today.";
    appendCommsLog("N.O.R.A.", welcome, false);
    logEvent("INFO", "BOOT_COMPLETE", isHotReload ? "Seamless hot-reload complete" : "Automatic 0-100% initialization finished");

    state.isListening = false;
    micDot?.classList.remove("listening");
    if (liveTranscriptText) {
      liveTranscriptText.textContent = "Mikrofon nonaktif — mode siaran & komentar live aktif.";
    }
    window.arcHUD?.setState?.(
      "STANDBY",
      isTikTokHostBusy()
        ? (state.tiktokStatus === "live" ? "TIKTOK LIVE HOST ACTIVE" : "MENUNGGU TIKTOK LIVE")
        : "ALL SYSTEMS NOMINAL"
    );
    if (!isHotReload) {
      await speakJarvis(welcome, true);
    }
  }

  // Bind initialize button immediately at top so it ALWAYS responds even before bottom listeners run!
  if (btnInitHud) {
    btnInitHud.addEventListener("click", () => {
      try {
        window.jarvisSFX?.init();
      } catch (e) {}
      autoStartJarvis(true);
    });
  }

  function enterFullscreenIfPossible() {
    if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
      document.documentElement.requestFullscreen().catch(() => {});
    }
  }

  // If browser autoplay policy blocked the very first welcome audio before user touched the page,
  // speak it, enter Full Screen, and unlock AudioContext on their first click/keypress anywhere.
  function unlockAudioOnFirstInteraction() {
    window.jarvisSFX?.init();
    window.arcHUD?.resumeAudioContext?.();
    enterFullscreenIfPossible();
    if (state.pendingWelcomeText) {
      const txt = state.pendingWelcomeText;
      state.pendingWelcomeText = "";
      speakJarvis(txt);
    }
    if (state.autoListen && !state.isListening) {
      toggleVoiceListening(true);
    }
    window.removeEventListener("click", unlockAudioOnFirstInteraction);
    window.removeEventListener("keydown", unlockAudioOnFirstInteraction);
  }
  window.addEventListener("click", unlockAudioOnFirstInteraction);
  window.addEventListener("keydown", unlockAudioOnFirstInteraction);

  // =========================================================================
  // 3. FOOLPROOF COPYABLE CONVERSATION TRANSCRIPT LOG & TACTICAL CARD UPDATES
  // =========================================================================
  function copyTextToClipboard(textStr, bannerEl = null, customMsg = null) {
    let copiedOk = false;

    // 1. Synchronous DOM selection + execCommand('copy') while inside the user click gesture!
    try {
      const ta = document.createElement("textarea");
      ta.value = textStr;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "4px";
      ta.style.left = "4px";
      ta.style.width = "2px";
      ta.style.height = "2px";
      ta.style.padding = "0";
      ta.style.border = "none";
      ta.style.opacity = "0.01";
      ta.style.zIndex = "9999";
      document.body.appendChild(ta);
      ta.focus({ preventScroll: true });
      ta.select();
      ta.setSelectionRange(0, textStr.length);
      copiedOk = document.execCommand("copy");
      document.body.removeChild(ta);
    } catch (e) {
      copiedOk = false;
    }

    // 2. Also write via modern Clipboard API
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(textStr).catch(() => {});
      copiedOk = true;
    }

    // 3. If browser still restricts programmatic clipboard, auto-open the selectable text box & highlight all!
    if (!copiedOk && transcriptRawTextarea) {
      transcriptRawTextarea.value = textStr;
      transcriptRawTextarea.classList.remove("hidden");
      transcriptRawTextarea.focus();
      transcriptRawTextarea.select();
    }

    if (bannerEl) {
      bannerEl.textContent = customMsg || "COPIED TO CLIPBOARD — PRESS CTRL+V IN CHAT";
      bannerEl.classList.remove("hidden");
      clearTimeout(bannerEl._hideTimer);
      bannerEl._hideTimer = setTimeout(() => bannerEl.classList.add("hidden"), 3600);
    }
    try {
      window.jarvisSFX.commandAck();
    } catch (e) {}
  }

  function buildConversationTranscriptText() {
    const lines = [];
    lines.push("=== N.O.R.A. CONVERSATION TRANSCRIPT ===");
    lines.push(`Timestamp: ${new Date().toISOString()}`);
    lines.push(`Total Messages: ${state.conversationTranscript.length}`);
    lines.push("");

    if (!state.conversationTranscript.length) {
      lines.push("(No conversation recorded yet)");
    } else {
      state.conversationTranscript.forEach((m) => {
        const flagNote = m.flagged ? " [KURANG TEPAT]" : "";
        const routeNote =
          !m.isUser && m.route
            ? ` (${m.route}${m.latencyMs ? ` · ${(m.latencyMs / 1000).toFixed(2)}s` : ""})`
            : "";
        lines.push(`[${m.time}] ${m.speaker}${routeNote}${flagNote}: ${m.text}`);
        if (!m.isUser) lines.push("");
      });
    }
    lines.push("=== END OF TRANSCRIPT ===");
    return lines.join("\n");
  }

  function refreshRawTranscriptBox() {
    if (transcriptRawTextarea && !transcriptRawTextarea.classList.contains("hidden")) {
      transcriptRawTextarea.value = buildConversationTranscriptText();
    }
  }

  if (btnCopyTranscript) {
    btnCopyTranscript.addEventListener("click", () => {
      const txt = buildConversationTranscriptText();
      copyTextToClipboard(txt, transcriptCopyBanner, `COPIED ${state.conversationTranscript.length} MESSAGES — TINGGAL CTRL+V DI CHAT!`);
    });
  }

  if (btnRawTranscript && transcriptRawTextarea && commsLog) {
    btnRawTranscript.addEventListener("click", () => {
      state.rawTranscriptVisible = !state.rawTranscriptVisible;
      transcriptRawTextarea.classList.toggle("hidden", !state.rawTranscriptVisible);
      commsLog.style.display = state.rawTranscriptVisible ? "none" : "flex";
      btnRawTranscript.textContent = state.rawTranscriptVisible ? "CARD VIEW" : "SELECT TEXT";
      if (state.rawTranscriptVisible) {
        transcriptRawTextarea.value = buildConversationTranscriptText();
        transcriptRawTextarea.focus();
        transcriptRawTextarea.select();
        if (transcriptCopyBanner) {
          transcriptCopyBanner.textContent = "SEMUA TEKS TERBLOK — TEKAN CTRL+C UNTUK MENYALIN";
          transcriptCopyBanner.classList.remove("hidden");
        }
      } else if (transcriptCopyBanner) {
        transcriptCopyBanner.classList.add("hidden");
      }
    });
  }

  function appendCommsLog(speaker, text, isUser = false, meta = null) {
    const displaySpeaker = isUser ? "YOU" : (speaker === "J.A.R.V.I.S." ? "N.O.R.A." : speaker);
    const timeStr = new Date().toLocaleTimeString("en-US", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });

    if (isUser) {
      state.lastUserMessage = text;
    }

    const record = {
      id: Date.now() + Math.random(),
      time: timeStr,
      speaker: displaySpeaker,
      text,
      isUser,
      route: meta?.route || "",
      latencyMs: meta?.latencyMs || 0,
      pairedUserText: !isUser ? state.lastUserMessage : "",
      flagged: false,
    };
    state.conversationTranscript.push(record);
    if (state.conversationTranscript.length > 120) {
      state.conversationTranscript.shift();
    }
    refreshRawTranscriptBox();

    const entry = document.createElement("div");
    entry.className = `comms-entry ${isUser ? "user" : "jarvis"}`;

    const routeBadgeHtml =
      !isUser && record.route
        ? `<span class="comms-route-tag">${record.route}${record.latencyMs ? ` · ${(record.latencyMs / 1000).toFixed(2)}s` : ""}</span>`
        : "";
    const flagBtnHtml = !isUser
      ? `<button type="button" class="comms-mini-btn flag-btn" title="Tandai kurang tepat & langsung salin ke clipboard">FLAG &amp; COPY</button>`
      : "";

    entry.innerHTML = `
      <div class="comms-meta">
        <span class="comms-speaker">${displaySpeaker}</span>
        <div class="comms-meta-right">
          ${routeBadgeHtml}
          <span>${timeStr}</span>
          <button type="button" class="comms-mini-btn copy-turn-btn" title="Salin percakapan ini ke clipboard">COPY</button>
          ${flagBtnHtml}
        </div>
      </div>
      <div class="comms-text"></div>
    `;
    const textBox = entry.querySelector(".comms-text");
    const paragraphs = String(text || "").split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
    if (paragraphs.length > 1) {
      paragraphs.forEach((pText) => {
        const pEl = document.createElement("p");
        pEl.className = "comms-para";
        pEl.textContent = pText;
        textBox.appendChild(pEl);
      });
    } else {
      textBox.textContent = text;
    }

    const buildSnippetForTurn = () => {
      if (!isUser && record.pairedUserText) {
        const metaTag = record.route ? ` (${record.route}${record.latencyMs ? ` · ${(record.latencyMs / 1000).toFixed(2)}s` : ""})` : "";
        return (
          `[${timeStr}] YOU: ${record.pairedUserText}\n` +
          `[${timeStr}] N.O.R.A.${metaTag}${record.flagged ? " [KURANG TEPAT]" : ""}: ${text}`
        );
      }
      return `[${timeStr}] ${displaySpeaker}: ${text}`;
    };

    const copyBtn = entry.querySelector(".copy-turn-btn");
    if (copyBtn) {
      copyBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        copyTextToClipboard(buildSnippetForTurn(), transcriptCopyBanner, "PERCAKAPAN INI DISALIN — TINGGAL CTRL+V DI CHAT!");
      });
    }

    const flagBtn = entry.querySelector(".flag-btn");
    if (flagBtn) {
      flagBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        record.flagged = !record.flagged;
        entry.classList.toggle("flagged", record.flagged);
        flagBtn.textContent = record.flagged ? "FLAGGED" : "FLAG & COPY";
        refreshRawTranscriptBox();
        if (record.flagged) {
          copyTextToClipboard(
            buildSnippetForTurn(),
            transcriptCopyBanner,
            "DITANDAI & DISALIN — TEMPEL (CTRL+V) DI CHAT!"
          );
        }
      });
    }

    if (commsLog) commsLog.prepend(entry);
  }

  function updateTacticalCard() {
    // Removed per user request (responses live in clean Conversation Transcript & Visual Skill Deck)
  }

  // =========================================================================
  // 4. BRITISH VOICE SYNTHESIS & PAUSING MIC DURING SPEECH
  // =========================================================================
  function isTikTokHostBusy() {
    return state.tiktokStatus === "live" || state.tiktokStatus === "connecting" || state.tiktokStatus === "waiting";
  }

  function pauseMicDuringTTS() {
    if (state.transcriptDebounceTimer) {
      clearTimeout(state.transcriptDebounceTimer);
      state.transcriptDebounceTimer = null;
    }
    state.pendingTranscript = "";
    if (state.isListening && state.recognition && !state.micPausedForTTS) {
      state.micPausedForTTS = true;
      try {
        state.recognition.abort();
      } catch (e) {
        // ignore
      }
    }
  }

  function resumeMicAfterTTS() {
    state.isSpeaking = false;
    state.speechCooldownUntil = Date.now() + 700;

    // Drain queued TikTok Live host replies sequentially without overlapping audio
    if (state.tiktokQueue.length > 0 && state.tiktokAutoReply) {
      const nextEv = state.tiktokQueue.shift();
      window.arcHUD.setState("PROCESSING", "PREPARING LIVE REPLY");
      setTimeout(() => {
        if (!state.isSpeaking && nextEv && nextEv.reply) {
          speakJarvis(nextEv.reply, false, nextEv.tts_chunks || null);
        }
      }, 240);
      return;
    }

    if (state.pendingPageReload) {
      state.pendingPageReload = false;
      setTimeout(() => {
        const u = new URL(window.location.href);
        u.searchParams.set("hotreload", "1");
        window.location.replace(u.toString());
      }, 150);
      return;
    }

    state.micPausedForTTS = false;
    state.isListening = false;
    micDot?.classList.remove("listening");
    window.arcHUD.setState(
      "STANDBY",
      isTikTokHostBusy() ? "TIKTOK LIVE HOST ACTIVE" : "ALL SYSTEMS NOMINAL"
    );
    if (liveTranscriptText) {
      liveTranscriptText.textContent = "Mikrofon nonaktif — mode siaran & komentar live aktif.";
    }
    const subEl = document.getElementById("hud-substate");
    if (subEl && (state.tiktokStatus === "live" || state.tiktokStatus === "waiting")) {
      const savedU = localStorage.getItem("nora_tt_user") || "";
      subEl.textContent = state.tiktokStatus === "live"
        ? `TIKTOK LIVE · @${savedU}`
        : `MENUNGGU LIVE · @${savedU}`;
    }
    if (state.autoCloseVisualOnSpeechEnd) {
      state.autoCloseVisualOnSpeechEnd = false;
      setTimeout(() => {
        if (!state.isSpeaking && vsdDeck && !vsdDeck.classList.contains("hidden")) {
          vsdDeck.classList.add("hidden");
          if (hudCenterSec) hudCenterSec.classList.remove("has-visual-deck");
        }
        if (state.openedExternalSourceUrl) {
          const extTarget = state.openedExternalSourceUrl;
          state.openedExternalSourceUrl = "";
          fetch("/api/quick-action", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action_type: "close_web_source", target: extTarget }),
          }).catch(() => {});
        }
      }, 650);
    }
  }

  const speechBubbleEl = document.getElementById("nora-speech-bubble");
  const speechBubbleTextEl = document.getElementById("nora-speech-bubble-text");
  let bubbleRafId = null;
  let bubbleTimerId = null;

  function hideSpeechBubble() {
    if (bubbleRafId) {
      cancelAnimationFrame(bubbleRafId);
      bubbleRafId = null;
    }
    if (bubbleTimerId) {
      clearInterval(bubbleTimerId);
      bubbleTimerId = null;
    }
    if (speechBubbleEl) speechBubbleEl.classList.add("hidden");
    if (speechBubbleTextEl) {
      speechBubbleTextEl.classList.remove("is-typing");
      speechBubbleTextEl.textContent = "";
    }
  }

  function startSpeechBubbleChunk(chunkText, audioEl = null) {
    hideSpeechBubble();
    if (!speechBubbleEl || !speechBubbleTextEl) return;
    const fullText = String(chunkText || "").replace(/\s+/g, " ").trim();
    if (!fullText) return;

    speechBubbleEl.classList.remove("hidden");
    speechBubbleTextEl.classList.add("is-typing");
    let shownChars = 1;
    speechBubbleTextEl.textContent = fullText.slice(0, shownChars);
    const startMs = performance.now();

    const tick = () => {
      let targetChars;
      if (audioEl && Number.isFinite(audioEl.duration) && audioEl.duration > 0.15) {
        const progress = Math.max(0, Math.min(1, audioEl.currentTime / audioEl.duration));
        targetChars = Math.max(1, Math.min(fullText.length, Math.floor(progress * fullText.length * 1.04) + 1));
      } else {
        const elapsed = (performance.now() - startMs) / 1000;
        targetChars = Math.max(1, Math.min(fullText.length, Math.floor(elapsed * 16) + 1));
      }
      if (targetChars !== shownChars) {
        shownChars = targetChars;
        speechBubbleTextEl.textContent = fullText.slice(0, shownChars);
      }
      if (shownChars < fullText.length && !speechBubbleEl.classList.contains("hidden")) {
        bubbleRafId = requestAnimationFrame(tick);
      } else {
        speechBubbleTextEl.classList.remove("is-typing");
        bubbleRafId = null;
      }
    };
    bubbleRafId = requestAnimationFrame(tick);
  }

  function splitIntoSpeechChunks(text, maxLen = 165) {
    const flat = String(text).replace(/\s+/g, " ").trim();
    const sentences = flat.split(/(?<=[.!?]["')\]]*)\s+/).filter(Boolean);
    if (!sentences.length) return [flat];
    const chunks = [];
    let cur = "";
    for (const raw of sentences) {
      let t = raw.trim();
      if (!t) continue;
      if ((cur + " " + t).trim().length <= maxLen) {
        cur = (cur + " " + t).trim();
        continue;
      }
      if (cur) chunks.push(cur);
      cur = "";
      while (t.length > maxLen) {
        let idx = t.lastIndexOf(" ", maxLen);
        if (idx < 50) idx = maxLen;
        chunks.push(t.slice(0, idx).trim());
        t = t.slice(idx).trim();
      }
      cur = t;
    }
    if (cur) chunks.push(cur);
    return chunks.length ? chunks : [flat];
  }

  function stopSpeaking() {
    state.speakToken += 1;
    hideSpeechBubble();
    window.arcHUD.setSpeechChunk?.("", null);
    if (state.currentAudio) {
      state.currentAudio.pause();
      state.currentAudio = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    resumeMicAfterTTS();
  }

  // Speaks long answers as a gapless chain of short TTS chunks (next chunk is pre-fetched while the current one plays).
  async function speakJarvis(text, isInitialBoot = false, serverChunks = null) {
    if (!text) return;
    if (state.currentAudio) {
      state.currentAudio.pause();
      state.currentAudio = null;
    }
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    hideSpeechBubble();

    const token = ++state.speakToken;
    const flatText = String(text).replace(/\s+/g, " ").trim();
    const parts = (Array.isArray(serverChunks) && serverChunks.length)
      ? serverChunks
      : splitIntoSpeechChunks(flatText, 165);
    state.isSpeaking = true;
    pauseMicDuringTTS();
    // Stay calm/silent until actual audio output starts playing out of speakers!
    window.arcHUD.setSpeechChunk?.("", null);
    window.arcHUD.setState("PROCESSING", "PREPARING VOICE");

    const makeAudio = (chunkText) => {
      const a = new Audio();
      a.crossOrigin = "anonymous";
      a.preload = "auto";
      a.src = `/api/tts?text=${encodeURIComponent(chunkText)}&voice=${encodeURIComponent(state.selectedVoice)}`;
      return a;
    };

    let idx = 0;
    let upcoming = makeAudio(parts[0]);
    let chunkWatchdog = null;
    const armChunkWatchdog = () => {
      if (chunkWatchdog) clearTimeout(chunkWatchdog);
      chunkWatchdog = setTimeout(() => {
        if (token === state.speakToken && state.isSpeaking && (!state.currentAudio || (state.currentAudio.paused && state.currentAudio.readyState === 0))) {
          resumeMicAfterTTS();
        }
      }, 22000);
    };

    const playNext = async () => {
      if (token !== state.speakToken) return;
      if (chunkWatchdog) {
        clearTimeout(chunkWatchdog);
        chunkWatchdog = null;
      }
      if (idx >= parts.length) {
        state.currentAudio = null;
        hideSpeechBubble();
        window.arcHUD.setSpeechChunk?.("", null);
        resumeMicAfterTTS();
        return;
      }
      const audio = upcoming;
      const myIdx = idx;
      idx += 1;
      if (idx < parts.length) upcoming = makeAudio(parts[idx]);

      state.currentAudio = audio;
      armChunkWatchdog();
      await window.arcHUD.connectAudioElement(audio);

      audio.onplaying = () => {
        if (token !== state.speakToken) return;
        if (chunkWatchdog) {
          clearTimeout(chunkWatchdog);
          chunkWatchdog = null;
        }
        if (liveTranscriptText) liveTranscriptText.textContent = `N.O.R.A. // "${parts[myIdx]}"`;
        startSpeechBubbleChunk(parts[myIdx], audio);
        window.arcHUD.setSpeechChunk?.(parts[myIdx], audio);
        window.arcHUD.setState("SPEAKING", "HOLOGRAPHIC VOICE ACTIVE");
      };
      audio.onwaiting = () => {
        // Keep SPEAKING lip state intact during transient buffering so speech visual never cuts out
      };
      audio.onpause = () => {
        // Ignore transient pause events before audio finishes naturally
      };
      audio.onended = () => playNext();
      let retryCount = 0;
      audio.onerror = () => {
        if (token !== state.speakToken) return;
        if (retryCount < 3) {
          retryCount += 1;
          setTimeout(() => {
            if (token !== state.speakToken) return;
            audio.src = `/api/tts?text=${encodeURIComponent(parts[myIdx])}&voice=${encodeURIComponent(state.selectedVoice)}&retry=${retryCount}`;
            audio.play().catch(() => {
              if (retryCount >= 3) playNext();
            });
          }, retryCount * 450);
          return;
        }
        if (chunkWatchdog) {
          clearTimeout(chunkWatchdog);
          chunkWatchdog = null;
        }
        logEvent("WARN", "TTS_SKIP_OFFLINE", "Audio stream unavailable; skipping robotic SAPI fallback");
        playNext();
      };
      try {
        await audio.play();
      } catch (err) {
        if (token !== state.speakToken) return;
        if (chunkWatchdog) {
          clearTimeout(chunkWatchdog);
          chunkWatchdog = null;
        }
        if (myIdx === 0 && /NotAllowedError|interact/i.test(String(err))) {
          state.pendingWelcomeText = text;
          resumeMicAfterTTS();
          liveTranscriptText.textContent = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice)
            ? "Klik layar N.O.R.A. sekali untuk membuka kunci suara, atau langsung berbicara..."
            : "Click anywhere once to unlock Nora's voice, or speak now...";
          return;
        }
        playNext();
      }
    };

    await playNext();
  }

  function speakBrowserFallback(text, token = null) {
    if (!("speechSynthesis" in window)) {
      resumeMicAfterTTS();
      return;
    }
    const myToken = token ?? state.speakToken;
    const voices = window.speechSynthesis.getVoices();
    const isId = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice);
    const isFemale = /aria|ava|sonia|gadis|jenny|emma|libby|michelle|female/i.test(state.selectedVoice);
    const noraVoice = isId
      ? voices.find((v) => /id[-_]id/i.test(v.lang) && (isFemale ? /gadis|female/i : /ardi|andika|male/i).test(v.name)) ||
        voices.find((v) => /id[-_]id/i.test(v.lang)) ||
        voices.find((v) => v.lang.startsWith("id"))
      : isFemale
        ? voices.find((v) => v.lang.startsWith("en") && /aria|ava|sonia|jenny|zira|hazel|susan|samantha|female/i.test(v.name)) ||
          voices.find((v) => v.lang.startsWith("en"))
        : voices.find((v) => v.lang.includes("en-GB") && /ryan|george|daniel|thomas|male/i.test(v.name)) ||
          voices.find((v) => /andrew|guy|david|mark|male/i.test(v.name)) ||
          voices.find((v) => v.lang.includes("en-GB")) ||
          voices.find((v) => v.lang.startsWith("en"));
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    const parts = splitIntoSpeechChunks(text, 220);
    parts.forEach((p, i) => {
      const utter = new SpeechSynthesisUtterance(p);
      utter.lang = isId ? "id-ID" : "en-US";
      utter.rate = 1.02;
      utter.pitch = isFemale ? 1.0 : 0.94;
      if (noraVoice) utter.voice = noraVoice;
      const finish = () => {
        window.arcHUD.setSpeechChunk?.("", null);
        if (i === parts.length - 1 && myToken === state.speakToken) {
          hideSpeechBubble();
          resumeMicAfterTTS();
        }
      };
      utter.onstart = () => {
        if (myToken !== state.speakToken) return;
        if (liveTranscriptText) liveTranscriptText.textContent = `N.O.R.A. // "${p}"`;
        startSpeechBubbleChunk(p, null);
        window.arcHUD.setSpeechChunk?.(p, null);
        window.arcHUD.setState("SPEAKING", "HOLOGRAPHIC VOICE ACTIVE");
      };
      utter.onend = finish;
      utter.onerror = finish;
      window.speechSynthesis.speak(utter);
    });
  }

  // =========================================================================
  // 5. SEND DIRECTIVE TO PYTHON JARVIS BRAIN (WITH E2E SELF-AUDIT)
  // =========================================================================
  async function sendDirective(rawText, sttMeta = null) {
    const message = rawText.trim();
    if (!message || state.isProcessing) return;

    // Instant barge-in: stop previous speech & pause mic cleanly while processing
    if (state.isSpeaking || state.currentAudio) {
      stopSpeaking();
    }
    pauseMicDuringTTS();

    const tReqStart = performance.now();
    const activeStt = sttMeta || state.lastSttMeta || { confidence: 1.0, alternatives: [message], debounceMs: 0, speechFinishedAt: tReqStart };
    state.isProcessing = true;
    window.jarvisSFX.processTick();
    appendCommsLog("OPERATOR", message, true);
    liveTranscriptText.textContent = `PROCESSING // "${message}"`;
    window.arcHUD.setState("PROCESSING", "SYNTHESIZING RESPONSE");
    logEvent("INFO", "USER_INPUT", message, {
      mic_conf_pct: Math.round((activeStt.confidence || 0.95) * 100),
      stt_alternatives: activeStt.alternatives || [message],
    });

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message }),
      });

      if (!res.ok) {
        throw new Error(`HTTP ${res.status} from /api/chat`);
      }

      const data = await res.json();
      const tBackendDone = performance.now();
      const backendRoundtripMs = Math.round(tBackendDone - tReqStart);
      const e2eTotalMs = Math.round(
        activeStt.speechFinishedAt && activeStt.speechFinishedAt <= tReqStart
          ? tBackendDone - activeStt.speechFinishedAt
          : backendRoundtripMs
      );
      state.isProcessing = false;

      // Update live E2E Latency indicators on the HUD
      const e2eSecStr = `${(e2eTotalMs / 1000).toFixed(2)}s`;
      if (metaTurnLatency) metaTurnLatency.textContent = `E2E LATENCY · ${e2eSecStr}`;

      window.jarvisSFX.commandAck();
      appendCommsLog("N.O.R.A.", data.reply, false, {
        route: data.debug?.route || data.provider || "DIRECT",
        latencyMs: e2eTotalMs,
      });
      logEvent("INFO", "NORA_REPLY", data.reply, {
        ...(data.debug || { provider: data.provider }),
        e2e_total_ms: e2eTotalMs,
      });

      if (data.visual_module) {
        renderVisualModule(data.visual_module);
      } else if (vsdDeck) {
        vsdDeck.classList.add("hidden");
        if (hudCenterSec) hudCenterSec.classList.remove("has-visual-deck");
      }

      handleHudAction(data.action);
      await speakJarvis(data.reply, false, data.tts_chunks);
    } catch (err) {
      state.isProcessing = false;
      logEvent("ERROR", "CHAT_API_FAILURE", err.message, { input: message });
      const errMsg = "I apologize. I encountered a communication error with the backend server. Please verify the local server is running.";
      appendCommsLog("N.O.R.A.", errMsg, false);
      await speakJarvis(errMsg);
    }
  }

  // =========================================================================
  // 6. FRONTEND HUD ACTIONS & TIMERS
  // =========================================================================
  function handleHudAction(action) {
    if (!action || !action.type) return;

      if (action.type === "set_timer") {
      addCountdownTimer(action.seconds, action.label || "Tactical Timer");
    } else if (action.type === "cancel_timers") {
      state.timers = [];
      renderTimers();
    } else if (action.type === "hud_mode") {
      window.arcHUD.setTheme(action.mode);
    } else if (action.type === "clear_logs") {
      if (commsLog) commsLog.innerHTML = "";
    } else if (action.type === "open_url" && action.url) {
      state.openedExternalSourceUrl = action.url;
    } else if (action.type === "weather_update" && action.weather) {
      renderWeather(action.weather);
    } else if (action.type === "diagnostic_scan" && action.telemetry) {
      renderTelemetry(action.telemetry);
    } else if (action.type === "executive_briefing") {
      if (action.weather) renderWeather(action.weather);
      if (action.telemetry) renderTelemetry(action.telemetry);
    }
  }

  // =========================================================================
  // 6B. HOLOGRAPHIC SKILL VISUALIZATION ENGINE (BMKG, Market, Geo-Radar, Dossier)
  // =========================================================================
  const vsdDeck = document.getElementById("visual-skill-deck");
  const vsdBadge = document.getElementById("vsd-badge");
  const vsdTitle = document.getElementById("vsd-title");
  const vsdMeta = document.getElementById("vsd-meta");
  const vsdContent = document.getElementById("vsd-content");
  const hudCenterSec = document.querySelector(".hud-center");
  const btnCloseVsd = document.getElementById("btn-close-vsd");

  if (btnCloseVsd) {
    btnCloseVsd.addEventListener("click", () => {
      vsdDeck.classList.add("hidden");
      if (hudCenterSec) hudCenterSec.classList.remove("has-visual-deck");
    });
  }

  function getWeatherSvgIcon(iconType) {
    if (iconType === "rain" || iconType === "storm") {
      return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#00f3ff" stroke-width="2"><path d="M20 16.2A4.5 4.5 0 0 0 17.5 8h-1.8A7 7 0 1 0 4 14.9"/><path d="M16 14v6M8 14v6M12 16v6" stroke="#ffb703"/></svg>`;
    }
    if (iconType === "sun") {
      return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#ffb703" stroke-width="2"><circle cx="12" cy="12" r="5"/><path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2"/></svg>`;
    }
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#00f3ff" stroke-width="2"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/></svg>`;
  }

  function renderVisualModule(vm) {
    if (!vm || !vm.type || !vsdDeck || !vsdContent) return;
    state.autoCloseVisualOnSpeechEnd = Boolean(vm.auto_close_on_speech_end);
    vsdDeck.classList.remove("hidden");
    if (hudCenterSec) hudCenterSec.classList.add("has-visual-deck");

    if (vm.type === "bmkg_weather") {
      const w = vm.weather || {};
      vsdBadge.textContent = "LIVE WEATHER // METEOROLOGY";
      vsdTitle.textContent = `STASIUN METEOROLOGI // ${(w.location || "SURABAYA").toUpperCase()}`;
      vsdMeta.textContent = `LAT ${w.lat || -7.25}° · LON ${w.lon || 112.75}° · ${w.updated_at || "LIVE"}`;

      const days = Array.isArray(w.forecast_5d) ? w.forecast_5d : [];
      const forecastHtml = days
        .map(
          (d) => `
          <div class="bmkg-day-card">
            <div class="bmkg-day-name">${d.day}</div>
            <div>${getWeatherSvgIcon(d.icon)}</div>
            <div class="bmkg-day-temp">${d.temp_min}°–${d.temp_max}°C</div>
            <div class="bmkg-day-rain">HUJAN ${d.rain_prob}%</div>
          </div>`
        )
        .join("");

      vsdContent.innerHTML = `
        <div class="bmkg-alert-banner ${w.bmkg_level || "ok"}">
          <span><strong>STATUS CUACA:</strong> ${w.bmkg_status || "AMAN // KONDISI ATMOSFER TERKENDALI"}</span>
          <span>RAIN PROBABILITY: <strong>${w.rain_chance || 30}%</strong></span>
        </div>
        <div class="bmkg-top-grid">
          <div class="bmkg-radar-box" title="Live Doppler Precipitation Radar">
            <div class="bmkg-radar-sweep"></div>
            <div class="bmkg-rain-cell" style="top: 28px; left: 54px;"></div>
            <div class="bmkg-rain-cell" style="top: 62px; left: 32px; width: 18px; height: 12px;"></div>
          </div>
          <div class="bmkg-main-temp">
            <div class="bmkg-temp-big">${w.temp_c || 30}°C</div>
            <div class="bmkg-cond-lbl">${(w.condition || "PARTLY CLOUDY").toUpperCase()}</div>
            <div class="bmkg-feels-lbl">FEELS LIKE · ${w.feels_like_c || w.temp_c || 32}°C</div>
          </div>
          <div class="bmkg-metrics-grid">
            <div class="bmkg-metric-cell">
              <div class="bmkg-m-lbl">KELEMBAPAN (RH)</div>
              <div class="bmkg-m-val">${w.humidity || 68}%</div>
            </div>
            <div class="bmkg-metric-cell">
              <div class="bmkg-m-lbl">ANGIN &amp; ARAH</div>
              <div class="bmkg-m-val">${w.wind_kmh || 14} km/h ${w.wind_dir || "SE"}</div>
            </div>
            <div class="bmkg-metric-cell">
              <div class="bmkg-m-lbl">TEKANAN UDARA</div>
              <div class="bmkg-m-val">${w.pressure_hpa || 1009} hPa</div>
            </div>
            <div class="bmkg-metric-cell">
              <div class="bmkg-m-lbl">PELUANG HUJAN</div>
              <div class="bmkg-m-val">${w.rain_chance || 30}%</div>
            </div>
            <div class="bmkg-metric-cell">
              <div class="bmkg-m-lbl">INDEKS UV</div>
              <div class="bmkg-m-val">${w.uv_index || "7.0"}</div>
            </div>
            <div class="bmkg-metric-cell">
              <div class="bmkg-m-lbl">RADAR DOPPLER</div>
              <div class="bmkg-m-val">ACTIVE</div>
            </div>
          </div>
        </div>
        ${forecastHtml ? `<div class="bmkg-forecast-strip">${forecastHtml}</div>` : ""}
      `;
    } else if (vm.type === "market_terminal") {
      vsdBadge.textContent = "MARKET TERMINAL";
      vsdTitle.textContent = `${(vm.name || vm.symbol || "GLOBAL ASSET").toUpperCase()} [${vm.symbol || "LIVE"}]`;
      vsdMeta.textContent = "REAL-TIME EXCHANGE TELEMETRY";

      const pts = Array.isArray(vm.points) && vm.points.length >= 2 ? vm.points : [100, 101, 100.5, 102];
      const minP = Math.min(...pts);
      const maxP = Math.max(...pts);
      const span = maxP - minP || 1;
      const wSvg = 520;
      const hSvg = 72;
      const coords = pts.map((v, idx) => {
        const x = Math.round((idx / (pts.length - 1)) * (wSvg - 24) + 12);
        const y = Math.round(hSvg - 12 - ((v - minP) / span) * (hSvg - 24));
        return `${x},${y}`;
      });
      const polyStr = coords.join(" ");
      const areaStr = `12,${hSvg - 4} ${polyStr} ${wSvg - 12},${hSvg - 4}`;
      const isUp = (vm.change_pct ?? 0) >= 0;
      const strokeCol = isUp ? "#00ff9d" : "#ff2a54";
      const sign = isUp ? "▲ +" : "▼ ";

      const crossHtml = Array.isArray(vm.cross_rates)
        ? vm.cross_rates
            .map(
              (c) => `
              <div class="bmkg-metric-cell">
                <div class="bmkg-m-lbl">${c.pair}</div>
                <div class="bmkg-m-val">${c.val}</div>
              </div>`
            )
            .join("")
        : `
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">14D HIGH</div><div class="bmkg-m-val">${vm.high_str || "--"}</div></div>
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">14D LOW</div><div class="bmkg-m-val">${vm.low_str || "--"}</div></div>
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">PREV CLOSE</div><div class="bmkg-m-val">${vm.prev_str || "--"}</div></div>
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">UNIT / CURRENCY</div><div class="bmkg-m-val">${vm.unit || "USD"}</div></div>
        `;

      vsdContent.innerHTML = `
        <div class="mkt-top-row">
          <div>
            <span class="mkt-price-big">${vm.price_str}</span>
            <span style="font-family: var(--font-mono); font-size: 0.72rem; color: var(--text-muted); margin-left: 8px;">${vm.unit || ""}</span>
          </div>
          <span class="mkt-change-pill ${isUp ? "" : "down"}">${sign}${Math.abs(vm.change_pct || 0).toFixed(2)}%</span>
        </div>
        <div class="mkt-chart-box">
          <svg viewBox="0 0 ${wSvg} ${hSvg}" width="100%" height="100%" preserveAspectRatio="none">
            <polygon points="${areaStr}" fill="${isUp ? "rgba(0, 255, 157, 0.14)" : "rgba(255, 42, 84, 0.14)"}"></polygon>
            <polyline fill="none" stroke="${strokeCol}" stroke-width="2.2" points="${polyStr}"></polyline>
          </svg>
        </div>
        <div class="mkt-stats-strip">${crossHtml}</div>
      `;
    } else if (vm.type === "geo_radar") {
      vsdBadge.textContent = "GEO-SPATIAL RADAR";
      vsdTitle.textContent = `${vm.category || "VERIFIED LOCATIONS"} // ${vm.city || "SURABAYA"}`;
      vsdMeta.textContent = "OPENSTREETMAP SATELLITE GRID";

      const places = Array.isArray(vm.places) ? vm.places.slice(0, 4) : [];
      const pinsHtml = places
        .map((_, idx) => {
          const positions = [
            "top: 24px; left: 32px;",
            "top: 58px; left: 68px;",
            "top: 34px; left: 72px;",
            "top: 72px; left: 30px;",
          ];
          return `<div style="position:absolute; ${positions[idx % 4]} color:#ffb703; font-family:var(--font-mono); font-size:0.62rem; font-weight:bold;">●0${idx + 1}</div>`;
        })
        .join("");

      const cardsHtml = places
        .map(
          (p, idx) => `
          <div class="geo-venue-card">
            <div class="geo-v-name">[0${idx + 1}] ${p.name}</div>
            <div class="geo-v-road">${p.road}</div>
            <div class="geo-v-meta">
              <span>${p.area || vm.city} · ${p.lat}°, ${p.lon}°</span>
              <a href="${p.maps_url}" target="_blank" class="geo-map-link">▸ MAPS</a>
            </div>
          </div>`
        )
        .join("");

      vsdContent.innerHTML = `
        <div class="geo-grid">
          <div class="bmkg-radar-box">
            <div class="bmkg-radar-sweep"></div>
            ${pinsHtml}
          </div>
          <div class="geo-cards-list">${cardsHtml}</div>
        </div>
      `;
    } else if (vm.type === "intel_dossier") {
      vsdBadge.textContent = "INTEL DOSSIER";
      vsdTitle.textContent = `SUBJECT // ${(vm.title || "ARCHIVE").toUpperCase()}`;
      vsdMeta.textContent = (vm.description || "VERIFIED KNOWLEDGE GRAPH").toUpperCase();

      const photoHtml = vm.thumbnail
        ? `<img src="${vm.thumbnail}" alt="${vm.title}" />`
        : `<span style="font-family:var(--font-display); font-size:1.4rem; color:var(--primary);">${(vm.title || "J")[0]}</span>`;

      const factsHtml = (vm.sentences || [])
        .slice(0, 3)
        .map((s) => `<div class="dossier-fact-item">${s}</div>`)
        .join("");

      vsdContent.innerHTML = `
        <div class="dossier-grid">
          <div class="dossier-photo-frame">${photoHtml}</div>
          <div class="dossier-facts">${factsHtml}</div>
        </div>
      `;
    } else if (vm.type === "translation_matrix") {
      vsdBadge.textContent = "LINGUISTIC MATRIX";
      vsdTitle.textContent = `TRANSLATION // ${(vm.language || "TARGET").toUpperCase()}`;
      vsdMeta.textContent = "NEURAL PHONETIC & SCRIPT SYNTHESIS";

      vsdContent.innerHTML = `
        <div style="display:grid; grid-template-columns: 1fr 1fr; gap:10px; align-items:center;">
          <div class="bmkg-metric-cell">
            <div class="bmkg-m-lbl">SOURCE PHRASE (ENGLISH)</div>
            <div class="bmkg-m-val" style="font-size:1.05rem;">"${vm.source}"</div>
          </div>
          <div class="bmkg-metric-cell" style="border-color:var(--primary);">
            <div class="bmkg-m-lbl">TRANSLATION (${(vm.language || "").toUpperCase()})</div>
            <div class="bmkg-m-val" style="font-size:1.15rem; color:var(--primary);">${vm.translated}</div>
          </div>
        </div>
      `;
    } else if (vm.type === "system_matrix") {
      const t = vm.telemetry || {};
      vsdBadge.textContent = "HARDWARE MATRIX";
      vsdTitle.textContent = `WORKSTATION ARCHITECTURE // ${(t.system?.hostname || "HOST").toUpperCase()}`;
      vsdMeta.textContent = `UPTIME · ${t.system?.uptime || "00:00:00"}`;

      const procsHtml = (t.processes || [])
        .map((p) => `<div class="bmkg-metric-cell"><div class="bmkg-m-lbl">${p.name}</div><div class="bmkg-m-val">MEM ${p.mem}%</div></div>`)
        .join("");

      vsdContent.innerHTML = `
        <div class="bmkg-metrics-grid" style="margin-bottom:6px;">
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">CPU UTILIZATION</div><div class="bmkg-m-val">${t.cpu?.total || 0}% (${t.cpu?.count || 8} CORES)</div></div>
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">RAM ALLOCATION</div><div class="bmkg-m-val">${t.ram?.used_gb || 0} / ${t.ram?.total_gb || 0} GB (${t.ram?.percent || 0}%)</div></div>
          <div class="bmkg-metric-cell"><div class="bmkg-m-lbl">POWER &amp; STORAGE</div><div class="bmkg-m-val">BAT ${t.battery?.percent || 100}% · DISK ${t.disk?.percent || 0}%</div></div>
        </div>
        <div class="mkt-stats-strip">${procsHtml}</div>
      `;
    } else if (vm.type === "world_card") {
      vsdBadge.textContent = vm.badge || "WORLD DATABASE";
      vsdTitle.textContent = vm.title || "GLOBAL INTELLIGENCE MODULE";
      vsdMeta.textContent = vm.meta || "LIVE VERIFIED DATA";

      const thumbHtml = vm.image
        ? `<div class="world-card-thumb"><img src="${vm.image}" alt="" /></div>`
        : "";
      const statsHtml = Array.isArray(vm.stats) && vm.stats.length
        ? `<div class="world-card-stats">${vm.stats
            .map(
              (s) => `
              <div class="bmkg-metric-cell">
                <div class="bmkg-m-lbl">${s.label || ""}</div>
                <div class="bmkg-m-val">${s.value || "—"}</div>
              </div>`
            )
            .join("")}</div>`
        : "";
      const rowsHtml = Array.isArray(vm.rows) && vm.rows.length
        ? `<div class="world-card-rows">${vm.rows
            .map(
              (r) => `
              <div class="world-row-item">
                <div>
                  <div class="world-row-title">${r.title || ""}</div>
                  ${r.sub ? `<div class="world-row-sub">${r.sub}</div>` : ""}
                </div>
                ${r.right ? `<div class="world-row-right">${r.right}</div>` : ""}
              </div>`
            )
            .join("")}</div>`
        : "";

      vsdContent.innerHTML = `
        <div class="world-card-layout">
          ${thumbHtml}
          <div class="world-card-body">
            ${statsHtml}
            ${rowsHtml}
          </div>
        </div>
      `;
    } else if (vm.type === "web_source_panel") {
      vsdBadge.textContent = "LIVE SOURCES // AUTO-CLOSE";
      vsdTitle.textContent = (vm.title || "INTERNET CITATIONS").toUpperCase();
      vsdMeta.textContent = vm.auto_close_on_speech_end ? "CLOSES AFTER SPEECH" : "WEB ARCHIVE";

      const thumbHtml = vm.thumbnail
        ? `<div class="dossier-photo-frame"><img src="${vm.thumbnail}" alt="" /></div>`
        : "";
      const sources = Array.isArray(vm.sources) ? vm.sources.slice(0, 5) : [];
      const srcHtml = sources
        .map((s, idx) => `
          <div class="source-item-card">
            <div class="source-item-top">
              <span class="source-outlet-pill">[0${idx + 1}] ${(s.outlet || "WEB").toUpperCase()}</span>
              ${s.url ? `<a href="${s.url}" target="_blank" class="geo-map-link">OPEN SOURCE ↗</a>` : ""}
            </div>
            <div class="source-item-title">${s.title || ""}</div>
            ${s.snippet ? `<div class="source-item-snippet">${s.snippet}</div>` : ""}
          </div>
        `)
        .join("");

      vsdContent.innerHTML = `
        <div class="source-panel-grid">
          ${thumbHtml}
          <div class="source-cards-stack">${srcHtml || `<div class="dossier-fact-item">${vm.summary || ""}</div>`}</div>
        </div>
      `;
    } else if (vm.type === "media_player") {
      const isSp = (vm.platform || "").toUpperCase() === "SPOTIFY";
      vsdBadge.textContent = isSp ? "SPOTIFY // AUTOPLAY" : "YOUTUBE // AUTOPLAY";
      vsdTitle.textContent = (vm.title || vm.query || "NOW PLAYING").toUpperCase();
      vsdMeta.textContent = "ZERO-CLICK MEDIA STREAM ACTIVE";

      const artHtml = vm.cover
        ? `<img src="${vm.cover}" alt="" class="media-cover-img" />`
        : `<div class="media-eq-badge">${isSp ? "♫ SPOTIFY" : "▶ YOUTUBE"}</div>`;
      vsdContent.innerHTML = `
        <div class="media-player-card">
          ${artHtml}
          <div class="media-player-info">
            <div class="media-player-title">${vm.title || vm.query || "Streaming Audio"}</div>
            <div class="media-player-sub">Automatic playback started on ${isSp ? "Spotify Desktop" : "YouTube"}.</div>
            <div class="media-player-actions">
              <button class="mini-action-btn" id="btn-hud-playpause">PLAY / PAUSE</button>
              <button class="mini-action-btn" id="btn-hud-next">NEXT TRACK</button>
              ${vm.url ? `<a href="${vm.url}" target="_blank" class="geo-map-link">OPEN LINK ↗</a>` : ""}
            </div>
          </div>
        </div>
      `;
      document.getElementById("btn-hud-playpause")?.addEventListener("click", () => sendDirective("Pause music"));
      document.getElementById("btn-hud-next")?.addEventListener("click", () => sendDirective("Next song"));
    }
  }

  function addCountdownTimer(seconds, label) {
    const id = Date.now() + Math.random();
    state.timers.push({
      id,
      label,
      remaining: seconds,
      total: seconds,
      completed: false,
    });
    renderTimers();
  }

  function renderTimers() {
    if (!timersContainer) return;
    if (!state.timers.length) {
      timersContainer.innerHTML = `<div class="empty-timer-msg">No active timers.</div>`;
      return;
    }

    timersContainer.innerHTML = "";
    state.timers.forEach((t) => {
      const mins = Math.floor(t.remaining / 60);
      const secs = t.remaining % 60;
      const timeFormatted = `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;

      const div = document.createElement("div");
      div.className = `timer-item ${t.completed ? "done" : ""}`;
      div.innerHTML = `
        <div>
          <div class="timer-label">${t.label.toUpperCase()}</div>
          <div class="timer-time">${t.completed ? "COMPLETED" : timeFormatted}</div>
        </div>
        <button class="mini-action-btn" data-remove-id="${t.id}">✕</button>
      `;
      div.querySelector("button").addEventListener("click", () => {
        state.timers = state.timers.filter((item) => item.id !== t.id);
        renderTimers();
      });
      timersContainer.appendChild(div);
    });
  }

  setInterval(() => {
    let changed = false;
    state.timers.forEach((t) => {
      if (!t.completed && t.remaining > 0) {
        t.remaining -= 1;
        changed = true;
        if (t.remaining === 0) {
          t.completed = true;
          window.jarvisSFX.timerAlarm();
          const alertMsg = `Your countdown timer for ${t.label} has concluded.`;
          appendCommsLog("N.O.R.A.", alertMsg, false);
          speakJarvis(alertMsg);
        }
      }
    });
    if (changed) renderTimers();
  }, 1000);

  // =========================================================================
  // 7. RESILIENT ENGLISH SPEECH RECOGNITION WITH MULTI-ALTERNATIVE SELF-AUDIT
  // =========================================================================
  function initSpeechRecognition() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      const msg = "Web Speech API not supported in this browser. Use Google Chrome or Microsoft Edge.";
      liveTranscriptText.textContent = msg;
      logEvent("WARN", "SPEECH_API_UNSUPPORTED", msg);
      noteIssue("ERROR", "SPEECH_API_UNSUPPORTED", msg);
      return;
    }

    const rec = new SpeechRec();
    rec.lang = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice) ? "id-ID" : "en-US";
    rec.continuous = false; // Single-utterance auto-restart prevents Edge 30s 'network' socket drop!
    rec.interimResults = true;
    rec.maxAlternatives = 4;

    rec.onstart = () => {
      state.isListening = true;
      state.networkRetryCount = 0;
      btnMic?.classList.add("listening");
      micDot?.classList.add("listening");
      if (btnMicLabel) btnMicLabel.textContent = "VOICE LINK · ONLINE";
      if (!state.isSpeaking && !state.isProcessing) {
        window.arcHUD.setState("LISTENING", "VOICE INTERFACE ACTIVE");
      }
      if (liveTranscriptText) {
        liveTranscriptText.textContent = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice)
          ? "Tautan suara aktif — silakan bicara dalam Bahasa Indonesia atau Inggris..."
          : "Voice link online — awaiting voice directive...";
      }
    };

    rec.onresult = (event) => {
      if (state.isSpeaking || state.isProcessing || state.micPausedForTTS || Date.now() < state.speechCooldownUntil || isTikTokHostBusy()) {
        return;
      }

      let interim = "";
      let finalChunk = "";
      let bestConf = 0.94;
      let capturedAlts = [];

      for (let i = event.resultIndex; i < event.results.length; i++) {
        const resItem = event.results[i];
        const transcript = resItem[0].transcript;
        if (resItem.isFinal) {
          finalChunk += transcript + " ";
          if (typeof resItem[0].confidence === "number" && resItem[0].confidence > 0) {
            bestConf = resItem[0].confidence;
          }
          capturedAlts = Array.from(resItem).map((alt) => {
            const c = typeof alt.confidence === "number" && alt.confidence > 0 ? Math.round(alt.confidence * 100) : 92;
            return `${alt.transcript.trim()} (${c}%)`;
          });
        } else {
          interim += transcript;
        }
      }

      if (interim.trim()) {
        liveTranscriptText.textContent = `CAPTURING // "${interim.trim()}"`;
      }

      if (finalChunk.trim()) {
        const confPct = Math.round(bestConf * 100);
        if (metaMicConf) metaMicConf.textContent = `MIC CONFIDENCE · ${confPct}%`;

        state.pendingTranscript = (state.pendingTranscript + " " + finalChunk.trim()).trim();
        if (state.transcriptDebounceTimer) {
          clearTimeout(state.transcriptDebounceTimer);
        }
        // Wait slightly if user paused mid-clause on a preposition/conjunction (Indonesian & English)
        const looksIncomplete = /\b(the|a|an|about|for|to|of|with|from|by|uh|um|er|and|or|yang|di|ke|dari|tentang|mengenai|untuk|dengan|dan|atau|karena|kalau|jika|lalu|terus)[\.\,\!\?]*$/i.test(
          state.pendingTranscript
        );
        const waitMs = looksIncomplete ? 360 : 50;
        const sttSnapshot = {
          confidence: bestConf,
          alternatives: capturedAlts.length ? capturedAlts : [state.pendingTranscript],
          debounceMs: waitMs,
          speechFinishedAt: performance.now(),
        };
        state.lastSttMeta = sttSnapshot;

        // Sensitive Microphone Confidence & Phonetic Ambiguity Audit
        if (bestConf > 0 && bestConf < 0.80) {
          noteIssue(
            "WARN",
            "MIC_LOW_CONFIDENCE",
            `Low SpeechRecognition confidence (${confPct}%) for '${state.pendingTranscript}'. Alts: ${capturedAlts.join(" | ")}`,
            { heard: state.pendingTranscript, confidence_pct: confPct, alternatives: capturedAlts }
          );
        } else if (capturedAlts.length > 1) {
          logEvent("INFO", "MIC_STT_ALTERNATIVES", `Heard: '${state.pendingTranscript}' (${confPct}%)`, {
            alternatives: capturedAlts,
          });
        }

        state.transcriptDebounceTimer = setTimeout(() => {
          const fullSentence = state.pendingTranscript.trim();
          state.pendingTranscript = "";
          if (fullSentence.length >= 2) {
            sendDirective(fullSentence, sttSnapshot);
          }
        }, waitMs);
      }
    };

    rec.onerror = (e) => {
      if (e.error === "no-speech" || e.error === "aborted") {
        return; // Normal idle cycle
      }
      if (e.error === "network") {
        // Edge/Chromium periodically resets idle speech sockets with "network"; auto-recover smoothly
        state.networkRetryCount += 1;
        logEvent("INFO", "SPEECH_SOCKET_REFRESH", `Speech socket refreshed automatically (attempt ${state.networkRetryCount})`);
        return;
      }
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        state.autoListen = false;
        state.isListening = false;
        logEvent("ERROR", "MIC_PERMISSION_DENIED", "Microphone permission blocked by browser.");
        liveTranscriptText.textContent = "Microphone access denied. Allow microphone permission in browser address bar.";
        return;
      }
      logEvent("WARN", "SPEECH_REC_ERROR", `SpeechRecognition error: ${e.error}`);
    };

    rec.onend = () => {
      if (state.micPausedForTTS || state.isSpeaking || isTikTokHostBusy()) {
        return; // Will be resumed by resumeMicAfterTTS() after speech / TikTok Live ends
      }
      if (state.isListening && state.autoListen) {
        const backoffMs = state.networkRetryCount > 0 ? Math.min(2000, state.networkRetryCount * 450) : 120;
        setTimeout(() => {
          if (state.isListening && state.autoListen && !state.isSpeaking && !isTikTokHostBusy()) {
            try {
              rec.start();
            } catch (err) {
              // ignore if already running
            }
          }
        }, backoffMs);
      } else {
        state.isListening = false;
        btnMic?.classList.remove("listening");
        micDot?.classList.remove("listening");
        if (btnMicLabel) btnMicLabel.textContent = "VOICE LINK · OFF";
        if (!state.isSpeaking) {
          window.arcHUD.setState("STANDBY", "VOICE INTERFACE STANDBY");
        }
      }
    };

    state.recognition = rec;
  }

  function toggleVoiceListening(forceState = null) {
    if (!state.recognition) initSpeechRecognition();
    if (!state.recognition) return;

    const target = forceState !== null ? forceState : !state.isListening;
    if (target) {
      try {
        window.jarvisSFX.wakeChirp();
      } catch (e) {}
      state.isListening = true;
      try {
        state.recognition.start();
      } catch (e) {
        // Already running
      }
    } else {
      state.isListening = false;
      try {
        state.recognition.stop();
      } catch (e) {
        // Already stopped
      }
    }
  }

  // =========================================================================
  // 8. LIGHTWEIGHT UPLINK & ON-DEMAND TELEMETRY (5 SIDE PANELS REMOVED)
  // =========================================================================
  function renderTelemetry(data) {
    if (!data) return;
    const hostIdent = document.getElementById("host-ident");
    if (hostIdent && data.system?.hostname) {
      hostIdent.textContent = `WORKSTATION · ${data.system.hostname.toUpperCase()}`;
    }
  }

  function renderWeather(w) {
    // Weather is now projected directly onto the Holographic BMKG Visual Skill Deck (#visual-skill-deck)
    if (!w) return;
  }

  async function pollTelemetry() {
    try {
      const res = await fetch("/api/telemetry");
      if (res.ok) {
        const data = await res.json();
        renderTelemetry(data);
      }
    } catch (e) {}
  }

  async function refreshWeather() {
    // Handled on-demand via BMKG Visual Skill Deck
  }

  setInterval(() => {
    const hudTimeEl = document.getElementById("hud-time");
    const hudDateEl = document.getElementById("hud-date");
    if (!hudTimeEl && !hudDateEl) return;
    const now = new Date();
    if (hudTimeEl) {
      hudTimeEl.textContent = now.toLocaleTimeString("en-US", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
    }
    if (hudDateEl) {
      hudDateEl.textContent = now
        .toLocaleDateString("en-US", {
          weekday: "long",
          month: "short",
          day: "numeric",
          year: "numeric",
        })
        .toUpperCase();
    }
  }, 1000);

  // =========================================================================
  // 9. EVENT LISTENERS & AUTOMATIC BOOT ON LOAD (WORKS REGARDLESS OF READYSTATE)
  // =========================================================================
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      setTimeout(() => autoStartJarvis(false), 180);
    });
  } else {
    setTimeout(() => autoStartJarvis(false), 180);
  }

  btnMic?.addEventListener("click", () => {
    window.jarvisSFX?.init();
    window.arcHUD?.resumeAudioContext?.();
    toggleVoiceListening();
  });

  btnContinuousWake?.addEventListener("click", () => {
    state.autoListen = !state.autoListen;
    btnContinuousWake.classList.toggle("active", state.autoListen);
    btnContinuousWake.textContent = `AUTO-LISTEN · ${state.autoListen ? "ON" : "OFF"}`;
  });

  commandForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    window.jarvisSFX?.init();
    window.arcHUD?.resumeAudioContext?.();
    const val = commandInput.value.trim();
    if (val) {
      commandInput.value = "";
      sendDirective(val);
    }
  });

  btnStopSpeech?.addEventListener("click", () => {
    stopSpeaking();
  });

  window.addEventListener("keydown", (e) => {
    if (
      e.code === "Space" &&
      document.activeElement.tagName !== "INPUT" &&
      document.activeElement.tagName !== "SELECT" &&
      document.activeElement.tagName !== "TEXTAREA"
    ) {
      e.preventDefault();
      toggleVoiceListening();
    }
  });

  document.querySelectorAll(".q-btn, .sug-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.dataset.cmd;
      if (cmd) sendDirective(cmd);
    });
  });

  document.querySelectorAll("[data-timer-sec]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sec = parseInt(btn.dataset.timerSec, 10);
      sendDirective(`Nora, set a timer for ${sec} seconds`);
    });
  });

  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      window.jarvisSFX.commandAck();
      window.arcHUD.setTheme(btn.dataset.mode);
    });
  });

  const btnPortraitMode = document.getElementById("btn-portrait-mode");
  if (btnPortraitMode) {
    const syncPortraitBtn = () => {
      const isP = document.body.classList.contains("portrait-mode");
      btnPortraitMode.classList.toggle("active", isP);
      btnPortraitMode.textContent = isP ? "PORTRAIT · 9:16" : "WIDE · 16:9";
      window.arcHUD?.syncCanvasSize?.();
    };
    syncPortraitBtn();
    btnPortraitMode.addEventListener("click", () => {
      document.body.classList.toggle("portrait-mode");
      syncPortraitBtn();
    });
  }

  const btnFullscreen = document.getElementById("btn-fullscreen");
  if (btnFullscreen) {
    btnFullscreen.addEventListener("click", () => {
      if (!document.fullscreenElement) {
        document.documentElement.requestFullscreen().catch(() => {});
      } else if (document.exitFullscreen) {
        document.exitFullscreen().catch(() => {});
      }
    });
    document.addEventListener("fullscreenchange", () => {
      const isFs = Boolean(document.fullscreenElement);
      btnFullscreen.classList.toggle("active", isFs);
      btnFullscreen.textContent = isFs ? "EXIT FULLSCREEN" : "FULLSCREEN";
    });
  }

  const btnSfx = document.getElementById("btn-sfx-toggle");
  btnSfx?.addEventListener("click", () => {
    window.jarvisSFX.enabled = !window.jarvisSFX.enabled;
    btnSfx.classList.toggle("active", window.jarvisSFX.enabled);
    btnSfx.textContent = `AUDIO · ${window.jarvisSFX.enabled ? "ON" : "OFF"}`;
  });

  const btnClearComms = document.getElementById("btn-clear-comms");
  if (btnClearComms) {
    btnClearComms.addEventListener("click", () => {
      if (commsLog) commsLog.innerHTML = "";
      state.conversationTranscript = [];
      state.lastUserMessage = "";
      if (transcriptRawTextarea) transcriptRawTextarea.value = "";
      fetch("/api/chat/reset", { method: "POST" }).catch(() => {});
    });
  }

  const btnRefreshWeather = document.getElementById("btn-refresh-weather");
  if (btnRefreshWeather) {
    btnRefreshWeather.addEventListener("click", () => {
      sendDirective("Nora, what's the weather like?");
    });
  }

  const modal = document.getElementById("settings-modal");
  document.getElementById("btn-open-settings")?.addEventListener("click", async () => {
    modal?.classList.remove("hidden");
    try {
      const res = await fetch("/api/config");
      if (res.ok) {
        const cfg = await res.json();
        document.getElementById("cfg-provider").value = cfg.provider;
        document.getElementById("cfg-voice").value = cfg.voice;
        document.getElementById("cfg-title").value = cfg.user_title;
        document.getElementById("cfg-ollama-url").value = cfg.ollama_url;
        document.getElementById("cfg-ollama-model").value = cfg.ollama_model;
        if (cfg.has_api_key) {
          document.getElementById("cfg-api-key").value = "***KEEP***";
        }
        const elKeyInput = document.getElementById("cfg-elevenlabs-key");
        if (elKeyInput) {
          elKeyInput.value = cfg.has_elevenlabs_key ? "***KEEP***" : "";
        }
        const elHint = document.getElementById("elevenlabs-status-hint");
        if (elHint) {
          elHint.textContent = cfg.elevenlabs_error
            ? `Peringatan: ${cfg.elevenlabs_error}`
            : (cfg.has_elevenlabs_key ? "ElevenLabs Key tersimpan (siap dipakai jika izin Text-to-Speech aktif)." : "Kosongkan jika memakai suara Edge-TTS Gadis.");
          elHint.style.color = cfg.elevenlabs_error ? "#fca5a5" : "#93c5fd";
        }
      }
    } catch (e) {
      logEvent("ERROR", "CONFIG_LOAD_FAIL", e.message);
    }
  });

  document.getElementById("btn-close-settings")?.addEventListener("click", () => {
    modal?.classList.add("hidden");
  });

  document.getElementById("btn-test-voice")?.addEventListener("click", () => {
    state.selectedVoice = document.getElementById("cfg-voice").value;
    state.userTitle = document.getElementById("cfg-title").value.trim();
    const testText = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice)
      ? "Halo netizen! Aku Nora, AI Interactive Live Host. Yuk tes kemampuanku dengan tulis komentar di chat, dan jangan lupa gift-giftnya ya!"
      : "Hello! I am Nora, your AI Interactive Live Host. Write a comment to test my capabilities, and don't forget the gifts!";
    speakJarvis(testText);
  });

  document.getElementById("btn-save-settings")?.addEventListener("click", async () => {
    const payload = {
      provider: document.getElementById("cfg-provider").value,
      api_key: document.getElementById("cfg-api-key").value.trim(),
      elevenlabs_api_key: (document.getElementById("cfg-elevenlabs-key")?.value || "").trim(),
      voice: document.getElementById("cfg-voice").value,
      user_title: document.getElementById("cfg-title").value.trim(),
      ollama_url: document.getElementById("cfg-ollama-url").value.trim(),
      ollama_model: document.getElementById("cfg-ollama-model").value.trim(),
    };
    state.selectedVoice = payload.voice;
    state.userTitle = payload.user_title;
    if (state.recognition) {
      state.recognition.lang = /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice) ? "id-ID" : "en-US";
    }

    await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    modal.classList.add("hidden");
    window.jarvisSFX.commandAck();
    speakJarvis(
      /^(?:id-|elevenlabs:|gemini:|en-US-(?:Ava|Emma)Multilingual|en-US-AnaNeural)/i.test(state.selectedVoice)
        ? "Oke, pengaturan suara dan sistemku sudah kuperbarui ya."
        : "Neural core configuration updated."
    );
  });

  // =========================================================================
  // 10. TIKTOK LIVE AI HOST BRIDGE (REAL-TIME COMMENTS, GIFTS & VOICE REPLIES)
  // =========================================================================
  function initTikTokLiveBridge() {
    const btnPanel = document.getElementById("btn-tiktok-panel");
    const deck = document.getElementById("tiktok-live-deck");
    const btnClose = document.getElementById("btn-close-tiktok");
    const btnConnect = document.getElementById("btn-tiktok-connect");
    const btnStop = document.getElementById("btn-tiktok-stop");
    const btnTestComment = document.getElementById("btn-tiktok-test-comment");
    const btnTestGift = document.getElementById("btn-tiktok-test-gift");
    const btnStreamMode = document.getElementById("btn-tiktok-stream-mode");
    const inpUser = document.getElementById("tt-username");
    const inpCtx = document.getElementById("tt-context");
    const inpSim = document.getElementById("tt-sim-input");
    const chkAuto = document.getElementById("tt-auto-reply");
    const chkGifts = document.getElementById("tt-read-gifts");
    const statusDot = document.getElementById("tt-status-dot");
    const statusBadge = document.getElementById("tt-status-text");
    const liveMsgBox = document.getElementById("tt-live-msg");
    const inpEuler = document.getElementById("tt-euler-key");
    const btnApplyKey = document.getElementById("btn-tiktok-apply-key");
    const statsText = document.getElementById("tt-stats-text");
    const statusPill = document.getElementById("avatar-status-bar");

    if (!deck) return;

    // Restore remembered TikTok handle & stream topic cleanly on load
    const savedUserRaw = localStorage.getItem("nora_tt_user");
    const savedUser = (savedUserRaw && savedUserRaw.replace(/^@/, "").toLowerCase() === "rt03rangkah6")
      ? "nora.ai.official"
      : savedUserRaw;
    if (savedUserRaw && savedUser !== savedUserRaw) localStorage.setItem("nora_tt_user", savedUser);
    const savedCtx = localStorage.getItem("nora_tt_ctx");
    if (inpUser && !inpUser.value && savedUser) inpUser.value = `@${savedUser.replace(/^@/, "")}`;
    if (inpCtx && !inpCtx.value && savedCtx) inpCtx.value = savedCtx;

    const applyStatus = (s) => {
      if (!s) return;
      const prevStatus = state.tiktokStatus;
      state.tiktokStatus = s.status || "offline";
      state.tiktokAutoReply = s.auto_reply !== false;
      if (isTikTokHostBusy()) {
        pauseMicDuringTTS();
        if (!state.isSpeaking) {
          window.arcHUD?.setState?.("STANDBY", s.status === "live" ? "TIKTOK LIVE HOST ACTIVE" : "MENUNGGU TIKTOK LIVE");
        }
      } else if ((prevStatus === "live" || prevStatus === "connecting" || prevStatus === "waiting") && state.tiktokStatus === "offline" && state.micPausedForTTS && !state.isSpeaking) {
        resumeMicAfterTTS();
      }
      if (s.username) {
        localStorage.setItem("nora_tt_user", s.username);
        const curInp = (inpUser?.value || "").replace(/^@/, "").trim().toLowerCase();
        if (inpUser && document.activeElement !== inpUser && (!curInp || curInp === "rt03rangkah6")) {
          inpUser.value = `@${s.username}`;
        }
      }
      if (s.stream_context && inpCtx && !inpCtx.value) {
        inpCtx.value = s.stream_context;
      }
      if (inpEuler && s.has_euler_key) {
        inpEuler.placeholder = "Euler API Key tersimpan ✓ (kosongkan jika tidak ingin diganti)";
      }
      if (statusDot) {
        statusDot.classList.remove("live", "connecting", "waiting");
        if (s.status === "live") statusDot.classList.add("live");
        else if (s.status === "connecting" || s.status === "waiting") statusDot.classList.add("waiting");
      }
      if (statusBadge) {
        statusBadge.textContent =
          s.status === "live"
            ? `LIVE · @${s.username}`
            : s.status === "waiting"
            ? `MENUNGGU LIVE · @${s.username}`
            : s.status === "connecting"
            ? `CONNECTING...`
            : s.status === "error"
            ? "ERROR / CEK USERNAME"
            : "OFFLINE";
        statusBadge.title = s.status_message || "";
      }
      if (liveMsgBox && s.status_message) {
        liveMsgBox.textContent = s.status_message;
        liveMsgBox.classList.toggle("is-live", s.status === "live");
        liveMsgBox.classList.toggle("is-error", s.status === "error");
      }
      const hudSub = document.getElementById("hud-substate");
      if (hudSub && !state.isSpeaking) {
        if (s.status === "live") hudSub.textContent = `TIKTOK LIVE · @${s.username}`;
        else if (s.status === "waiting") hudSub.textContent = `MENUNGGU LIVE · @${s.username}`;
        else if (s.status === "offline") hudSub.textContent = "TIKTOK LIVE · KLIK UNTUK KONEK";
      }
      if (statsText && s.stats) {
        statsText.textContent = `KOMEN: ${s.stats.comments || 0} · GIFT: ${s.stats.gifts || 0} · DIJAWAB: ${s.stats.replies || 0}`;
      }
      if (btnPanel) {
        btnPanel.classList.toggle("tt-active", s.status === "live" || s.status === "connecting" || s.status === "waiting");
        btnPanel.textContent = s.status === "live" ? "TIKTOK · LIVE" : "TIKTOK LIVE";
      }
      if (btnConnect && btnStop) {
        const active = s.status === "live" || s.status === "connecting" || s.status === "waiting";
        btnConnect.classList.toggle("hidden", active);
        btnStop.classList.toggle("hidden", !active);
      }
      if (s.status === "error" && s.status_message && liveTranscriptText) {
        liveTranscriptText.textContent = s.status_message;
      }
    };

    const connectSSE = () => {
      if (state.tiktokSource) {
        try {
          state.tiktokSource.close();
        } catch (e) {}
      }
      const es = new EventSource("/api/tiktok/events");
      state.tiktokSource = es;

      es.addEventListener("tiktok_status", (e) => {
        try {
          applyStatus(JSON.parse(e.data));
        } catch (err) {}
      });

      es.addEventListener("tiktok_comment", (e) => {
        try {
          const d = JSON.parse(e.data);
          applyStatus({ status: state.tiktokStatus, stats: d.stats, username: (inpUser?.value || "").replace(/^@/, "") });
          appendCommsLog(`TIKTOK @${d.unique_id || d.nickname}`, d.comment, true);
        } catch (err) {}
      });

      es.addEventListener("tiktok_gift", (e) => {
        try {
          const d = JSON.parse(e.data);
          appendCommsLog(`TIKTOK GIFT @${d.unique_id || d.nickname}`, `Mengirim ${d.gift_count}x ${d.gift_name}`, true);
        } catch (err) {}
      });

      es.addEventListener("tiktok_reply", (e) => {
        try {
          const d = JSON.parse(e.data);
          if (d.stats && statsText) {
            statsText.textContent = `KOMEN: ${d.stats.comments || 0} · GIFT: ${d.stats.gifts || 0} · DIJAWAB: ${d.stats.replies || 0}`;
          }
          appendCommsLog("N.O.R.A. LIVE HOST", d.reply, false, d.provider);

          if (chkAuto?.checked !== false && d.reply) {
            window.arcHUD?.resumeAudioContext?.();
            if (state.isSpeaking) {
              if (state.tiktokQueue.length >= 4) state.tiktokQueue.shift();
              state.tiktokQueue.push(d);
            } else {
              speakJarvis(d.reply, false, d.tts_chunks || null);
            }
          }
        } catch (err) {}
      });

      es.addEventListener("frontend_reload", (e) => {
        try {
          const info = JSON.parse(e.data || "{}");
          if (info.kind === "css") {
            document.querySelectorAll('link[rel="stylesheet"]').forEach((lnk) => {
              const href = lnk.getAttribute("href") || "";
              if (href.includes("/css/hud.css")) {
                lnk.setAttribute("href", `/css/hud.css?v=${info.v || Date.now()}`);
              }
            });
            logEvent("INFO", "HOT_RELOAD", "Live CSS updated seamlessly without refresh");
          } else if (info.kind === "page") {
            if (state.isSpeaking || state.tiktokQueue.length > 0) {
              state.pendingPageReload = true;
            } else {
              const u = new URL(window.location.href);
              u.searchParams.set("hotreload", "1");
              window.location.replace(u.toString());
            }
          }
        } catch (err) {}
      });

      es.onerror = () => {
        setTimeout(() => {
          if (state.tiktokSource === es && es.readyState === EventSource.CLOSED) connectSSE();
        }, 4000);
      };
    };

    connectSSE();

    btnPanel?.addEventListener("click", () => {
      deck.classList.toggle("hidden");
    });
    statusPill?.addEventListener("click", () => {
      deck.classList.toggle("hidden");
      if (!deck.classList.contains("hidden")) inpUser?.focus();
    });
    const btnOpenFromSettings = document.getElementById("btn-open-tiktok-deck");
    btnOpenFromSettings?.addEventListener("click", () => {
      modal?.classList.add("hidden");
      deck.classList.remove("hidden");
      inpUser?.focus();
    });
    btnClose?.addEventListener("click", () => {
      deck.classList.add("hidden");
    });

    btnStreamMode?.addEventListener("click", () => {
      document.body.classList.add("obs-stream-mode");
    });
    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && document.body.classList.contains("obs-stream-mode")) {
        document.body.classList.remove("obs-stream-mode");
      }
    });

    btnConnect?.addEventListener("click", async () => {
      window.jarvisSFX?.init();
      window.arcHUD?.resumeAudioContext?.();
      const uname = (inpUser?.value || "").trim();
      if (!uname) {
        if (liveMsgBox) {
          liveMsgBox.textContent = "Masukkan @username TikTok dulu ya (misalnya @nama_akun).";
          liveMsgBox.classList.add("is-error");
        }
        liveTranscriptText.textContent = "Masukkan @username TikTok dulu ya (misalnya @nama_akun).";
        inpUser?.focus();
        return;
      }
      localStorage.setItem("nora_tt_user", uname.replace(/^@/, ""));
      localStorage.setItem("nora_tt_ctx", (inpCtx?.value || "").trim());
      pauseMicDuringTTS();
      const res = await fetch("/api/tiktok/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: uname,
          stream_context: (inpCtx?.value || "").trim(),
          auto_reply: chkAuto?.checked !== false,
          read_gifts: chkGifts?.checked !== false,
          euler_api_key: (inpEuler?.value || "").trim(),
        }),
      });
      if (inpEuler) inpEuler.value = "";
      const data = await res.json();
      applyStatus(data);
    });

    btnStop?.addEventListener("click", async () => {
      state.tiktokQueue = [];
      const res = await fetch("/api/tiktok/stop", { method: "POST" });
      applyStatus(await res.json());
    });

    btnApplyKey?.addEventListener("click", async () => {
      const keyVal = (inpEuler?.value || "").trim();
      const uname = (inpUser?.value || localStorage.getItem("nora_tt_user") || "").trim();
      if (!keyVal) {
        if (liveMsgBox) {
          liveMsgBox.textContent = "Tempel dulu Euler API Key (dari eulerstream.com) di kotak ini sebelum klik PAKAI KEY.";
          liveMsgBox.classList.add("is-error");
        }
        inpEuler?.focus();
        return;
      }
      if (!uname) {
        if (liveMsgBox) {
          liveMsgBox.textContent = "Masukkan @username TikTok dulu ya.";
          liveMsgBox.classList.add("is-error");
        }
        inpUser?.focus();
        return;
      }
      pauseMicDuringTTS();
      const res = await fetch("/api/tiktok/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: uname,
          stream_context: (inpCtx?.value || "").trim(),
          auto_reply: chkAuto?.checked !== false,
          read_gifts: chkGifts?.checked !== false,
          euler_api_key: keyVal,
        }),
      });
      if (inpEuler) inpEuler.value = "";
      applyStatus(await res.json());
    });

    const syncSettings = () => {
      fetch("/api/tiktok/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          stream_context: (inpCtx?.value || "").trim(),
          auto_reply: chkAuto?.checked !== false,
          read_gifts: chkGifts?.checked !== false,
        }),
      }).catch(() => {});
    };
    chkAuto?.addEventListener("change", syncSettings);
    chkGifts?.addEventListener("change", syncSettings);

    btnTestComment?.addEventListener("click", async () => {
      window.jarvisSFX?.init();
      window.arcHUD?.resumeAudioContext?.();
      const txt = (inpSim?.value || "").trim() || "Halo Nora! Kamu bisa baca komentar live TikTok beneran nih?";
      if (inpSim) inpSim.value = "";
      await fetch("/api/tiktok/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          viewer_name: "Kak Rina",
          comment: txt,
          stream_context: (inpCtx?.value || "").trim(),
        }),
      });
    });

    btnTestGift?.addEventListener("click", async () => {
      window.jarvisSFX?.init();
      window.arcHUD?.resumeAudioContext?.();
      await fetch("/api/tiktok/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          viewer_name: "Kak Budi",
          gift_name: "Mawar",
          gift_count: 5,
          stream_context: (inpCtx?.value || "").trim(),
        }),
      });
    });
  }

  initTikTokLiveBridge();
  pollTelemetry();
  setInterval(pollTelemetry, 15000);
})();

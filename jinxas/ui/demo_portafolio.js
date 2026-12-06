/* =========================================================
   demo_portafolio.js — Modo Evaluador y Timeline Portafolio (8 s)
   Separado de panel.html para mantener la UI productiva ligera y modular.
   ========================================================= */
(() => {
  'use strict';

  const bridge = window.__jinxDemoBridge;
  if (!bridge) return;

  const { state, dom, jinxUI } = bridge;

  function clearDemoTimers() {
    state.demoTimers.forEach((id) => clearTimeout(id));
    state.demoTimers = [];
  }

  function runSimAction(code) {
    if (code === '1') {
      jinxUI.setEstado(1);
      jinxUI.actualizarSatelite(1, 1, 'Umbral SNR', '14.2 dB · Esperando "Jinx"');
      jinxUI.addLog('INFO', 'Centinela en escucha pasiva (wake word: "Jinx").');
    } else if (code === '2') {
      jinxUI.setEstado(2);
      jinxUI.actualizarSatelite(2, 1, 'Whisper small (es)', 'Capturando voz...');
      jinxUI.addLog('INFO', 'Wake word detectado! Iniciando captura STT...');
    } else if (code === '3') {
      state.subMode = 'none';
      jinxUI.setEstado(3);
      jinxUI.actualizarSatelite(3, 1, 'Contexto RAM', '6 mensajes en historial');
      jinxUI.addLog('INFO', 'Consultando Ollama (qwen2.5:3b)...');
    } else if (code === '3rag') {
      jinxUI.setEstado(3);
      jinxUI.actualizarSatelite(3, 2, 'RAG FAISS Obsidian', 'Buscando 4 fragmentos en notas.md');
      jinxUI.addLog('INFO', 'RAG: 4 fragmentos recuperados de bóveda Obsidian.');
    } else if (code === '3tool') {
      jinxUI.setEstado(3);
      jinxUI.actualizarSatelite(3, 2, 'Tool ejecutándose', 'obtener_clima()');
      jinxUI.addLog('INFO', 'Tool call: obtener_clima()');
    } else if (code === '4') {
      jinxUI.setEstado(4);
      jinxUI.actualizarSatelite(4, 1, 'Voz Neural (Pygame)', 'Reproduciendo es-MX-DaliaNeural...');
      jinxUI.setTiempos({ stt: '0.42s', llm: '1.18s', tts: '0.35s', vel: '46.4 tok/s', ttfa: '0.68s' });
      jinxUI.setRespuesta('¡Listo! Revisé tus notas de Obsidian: la nueva interfaz 16-bit corre fluida en pywebview sin tocar tu VRAM.', '0.68s');
      jinxUI.addLog('INFO', 'TTS sintetizado (TTFA 0.68s, VEL 46.4 tok/s).');
    } else if (code === '5') {
      jinxUI.setEstado(5);
      jinxUI.setTiempos({ stt: '0.42s', llm: '1.18s', tts: '0.89s', vel: '46.4 tok/s', ttfa: '0.68s' });
      jinxUI.setRespuesta('¡Listo! Revisé tus notas de Obsidian: la nueva interfaz 16-bit corre fluida en pywebview sin tocar tu VRAM.', '0.68s');
      jinxUI.addLog('INFO', 'Pipeline completado. Esperando activación.');
    } else if (code === 'flush') {
      bridge.triggerFlush();
    } else if (code === 'error') {
      jinxUI.addLog('ERROR', 'Fallo simulado de conexión con servidor Ollama local.');
    }
  }

  document.querySelectorAll('[data-sim]').forEach((btn) => {
    btn.addEventListener('click', () => { clearDemoTimers(); runSimAction(btn.dataset.sim); });
  });

  const PORTFOLIO_DURATION = 8.0;
  const PORTFOLIO_LOGS = [
    [0.00, '00:00', 'INFO', 'Centinela local activo (Whisper tiny.en · wake: "Jinx").'],
    [0.85, '00:01', 'INFO', 'Wake word "Jinx" detectado. Capturando comando offline...'],
    [1.85, '00:02', 'INFO', 'Whisper small (es): transcripción lista (380 ms).'],
    [2.40, '00:02', 'INFO', 'RAG FAISS: 3 fragmentos recuperados de arquitectura.md.'],
    [3.55, '00:04', 'INFO', 'Tool call local: obtener_estado_sistema() -> OK.'],
    [4.70, '00:05', 'INFO', 'Síntesis TTS DaliaNeural activa (TTFA 620 ms · 46.4 tok/s).'],
    [6.65, '00:07', 'INFO', 'Turno completado. Pipeline listo para siguiente activación.'],
  ];
  let portfolioRafId = null;

  function setModoPortafolio(activo, wide = false) {
    const on = Boolean(activo);
    const isWide = Boolean(on && wide);
    state.portfolioActive = on;
    state._portfolioLogCount = -1;
    document.documentElement.classList.toggle('portfolio-demo', on);
    document.body.classList.toggle('portfolio-demo', on);
    document.documentElement.classList.toggle('portfolio-wide', isWide);
    document.body.classList.toggle('portfolio-wide', isWide);
    if (on) {
      state.telemetryOpen = true;
      dom.telemetryDrawer.classList.add('open');
      dom.btnTelemetry.classList.add('is-on');
      state.logsOpen = isWide;
      dom.logsDrawer.classList.toggle('open', isWide);
      dom.btnLogs.classList.toggle('is-on', isWide);
      jinxUI.configurar({
        MODELO_LLM: 'qwen2.5:3b',
        MODELO_WHISPER: 'small',
        IDIOMA_WHISPER: 'es',
        VOZ_TTS: 'es-MX-DaliaNeural',
        ciudad: 'Local',
      });
    }
    bridge.setupCanvasDpr();
    bridge.renderFrame(bridge.getSimTime());
  }

  function applyPortfolioTimeline(tSec) {
    const t = ((Number(tSec) || 0) % PORTFOLIO_DURATION + PORTFOLIO_DURATION) % PORTFOLIO_DURATION;
    const replyText = 'RAM al 38% (12.2 de 32 GB) y CPU al 14%. Tu nota de arquitectura está lista en FAISS.';
    const userPrompt = '» "¿Cómo está la RAM y mi nota de arquitectura?"';

    state.glitchUntil = 0;
    state.dizzyUntil = 0;
    state.pokeUntil = 0;
    state.bounceUntil = 0;
    state.externalEmotion = null;
    state.externalAudioUntil = 0;
    state.burstUntil = 0;
    state.smileHoldUntil = 0;
    state.ttsActive = null;
    dom.liveStatus.className = 'live-status';

    let step = 1;
    let subMode = 'none';
    let speaker = 'Jinx · Centinela';
    let statusTxt = 'Centinela · Wake "Jinx"';
    let latTxt = 'TTFA: --';
    let bodyTxt = 'Escucha local pasiva activa. Di "Jinx" para comenzar...';
    let chips = { stt: '--', llm: '--', tts: '--', vel: '--', ttfa: '--' };
    let sats = [
      'Umbral SNR · 14.2 dB · Esperando "Jinx"',
      'Whisper STT · small (es) en caché',
      'Ollama/RAG · Bóveda Obsidian lista',
      'Voz Pygame · es-MX-DaliaNeural lista'
    ];

    if (t < 0.85) {
      step = 1;
    } else if (t < 2.40) {
      step = 2;
      statusTxt = 'Whisper · Escuchando';
      sats[0] = 'Micrófono · Detectado: "¡Jinx!"';
      if (t < 1.85) {
        speaker = 'Jinx · Escuchando';
        sats[1] = 'Whisper small · Capturando voz offline...';
      } else {
        speaker = 'Tú · Whisper STT';
        bodyTxt = userPrompt;
        sats[1] = 'Whisper small · Transcripción lista';
        chips.stt = '380 ms';
      }
    } else if (t < 3.55) {
      step = 3;
      subMode = 'rag';
      dom.liveStatus.classList.add('step-3');
      statusTxt = 'Ollama · RAG Obsidian';
      speaker = 'Jinx · RAG Obsidian';
      bodyTxt = userPrompt;
      sats[0] = 'Micrófono · Detectado: "¡Jinx!"';
      sats[1] = 'Whisper small · Transcripción lista';
      sats[2] = 'RAG FAISS · 3 fragmentos (arquitectura.md)';
      chips.stt = '380 ms';
    } else if (t < 4.70) {
      step = 3;
      subMode = 'tool';
      dom.liveStatus.classList.add('step-3');
      statusTxt = 'Ollama · Tool activa';
      speaker = 'Jinx · Tool Activa';
      bodyTxt = userPrompt;
      sats[0] = 'Micrófono · Detectado: "¡Jinx!"';
      sats[1] = 'Whisper small · Transcripción lista';
      sats[2] = 'Tool Call · obtener_estado_sistema()';
      chips.stt = '380 ms';
      chips.llm = '740 ms';
      chips.vel = '46.4 tok/s';
    } else if (t < 6.65) {
      step = 4;
      state.ttsActive = true;
      dom.liveStatus.classList.add('step-4');
      statusTxt = 'Voz neural · Hablando';
      speaker = 'Jinx · Hablando';
      latTxt = 'TTFA: 620 ms';
      const p = Math.min(1, Math.max(0.05, (t - 4.70) / 0.90));
      bodyTxt = replyText.slice(0, Math.max(1, Math.round(replyText.length * p)));
      const amp = 0.52 + 0.34 * Math.sin(t * 16.0) + 0.14 * Math.cos(t * 27.0);
      state.externalAudioLevel = Math.max(0.1, Math.min(0.98, amp));
      state.externalAudioUntil = t + 0.5;
      sats[0] = 'Micrófono · Detectado: "¡Jinx!"';
      sats[1] = 'Whisper small · Transcripción lista';
      sats[2] = 'Tool Call · obtener_estado_sistema()';
      sats[3] = 'Pygame Mixer · DaliaNeural reproduciendo';
      chips = { stt: '380 ms', llm: '740 ms', tts: '310 ms', vel: '46.4 tok/s', ttfa: '620 ms' };
    } else {
      step = 5;
      dom.liveStatus.classList.add('step-5');
      statusTxt = 'Salida generada';
      speaker = 'Jinx · Respuesta';
      latTxt = 'TTFA: 620 ms';
      bodyTxt = replyText;
      state.burstUntil = 7.70;
      state.smileHoldUntil = 7.75;
      sats[0] = 'Micrófono · Detectado: "¡Jinx!"';
      sats[1] = 'Whisper small · Transcripción lista';
      sats[2] = 'Tool Call · obtener_estado_sistema()';
      sats[3] = 'Pygame Mixer · Turno completado';
      chips = { stt: '380 ms', llm: '740 ms', tts: '310 ms', vel: '46.4 tok/s', ttfa: '620 ms' };
    }

    state.step = step;
    state.subMode = subMode;
    dom.stepNodes.forEach((node) => {
      node.classList.toggle('active', Number(node.dataset.step) === step);
    });
    dom.statusText.textContent = statusTxt;
    dom.dialogueSpeaker.textContent = speaker;
    dom.dialogueLatency.textContent = latTxt;
    dom.dialogueText.textContent = bodyTxt;
    dom.mStt.textContent = chips.stt;
    dom.mLlm.textContent = chips.llm;
    dom.mTts.textContent = chips.tts;
    dom.mVel.textContent = chips.vel;
    dom.mTtfa.textContent = chips.ttfa;
    dom.satTxt1.textContent = sats[0];
    dom.satTxt2.textContent = sats[1];
    dom.satTxt3.textContent = sats[2];
    dom.satTxt4.textContent = sats[3];

    const visibles = PORTFOLIO_LOGS.filter(([at]) => t >= at);
    if (state._portfolioLogCount !== visibles.length) {
      state._portfolioLogCount = visibles.length;
      dom.logsBody.textContent = '';
      for (const [, tsLabel, lvl, msg] of visibles) {
        const row = document.createElement('div');
        row.className = 'log-line';
        const sHora = document.createElement('span');
        sHora.style.opacity = '0.6';
        sHora.textContent = tsLabel;
        const sNivel = document.createElement('span');
        sNivel.style.fontWeight = '700';
        sNivel.textContent = `[${lvl}]`;
        const sMsg = document.createElement('span');
        sMsg.textContent = msg;
        row.append(sHora, ' ', sNivel, ' ', sMsg);
        dom.logsBody.appendChild(row);
      }
      dom.btnLogs.textContent = `📜 ${visibles.length}`;
    }
  }

  function renderDemoAt(tSec) {
    if (portfolioRafId) {
      cancelAnimationFrame(portfolioRafId);
      portfolioRafId = null;
    }
    bridge.stopAnimLoop();
    state.manualClock = true;
    const clamped = Math.max(0, Number(tSec) || 0);
    bridge.setSimTime(clamped);
    applyPortfolioTimeline(clamped);
    bridge.renderFrame(clamped);
  }

  function detenerDemoPortafolio() {
    if (portfolioRafId) {
      cancelAnimationFrame(portfolioRafId);
      portfolioRafId = null;
    }
    state.manualClock = false;
    bridge.startAnimLoop();
  }

  function iniciarDemoPortafolio(opts = {}) {
    const loop = opts.loop !== false;
    const wide = Boolean(opts.wide);
    clearDemoTimers();
    detenerDemoPortafolio();
    setModoPortafolio(true, wide);
    state.manualClock = true;

    let t0 = null;
    let lastDraw = 0;
    const frameInterval = 1000 / 30;

    function stepLoop(now) {
      if (t0 === null) t0 = now;
      const elapsed = (now - t0) / 1000;
      if (!loop && elapsed >= PORTFOLIO_DURATION) {
        const endT = PORTFOLIO_DURATION - 0.001;
        bridge.setSimTime(endT);
        applyPortfolioTimeline(endT);
        bridge.renderFrame(endT);
        portfolioRafId = null;
        return;
      }
      if (now - lastDraw >= frameInterval || lastDraw === 0) {
        lastDraw = now;
        const t = loop ? (elapsed % PORTFOLIO_DURATION) : Math.min(PORTFOLIO_DURATION, elapsed);
        bridge.setSimTime(t);
        applyPortfolioTimeline(t);
        bridge.renderFrame(t);
      }
      portfolioRafId = requestAnimationFrame(stepLoop);
    }

    bridge.setSimTime(0);
    applyPortfolioTimeline(0);
    bridge.renderFrame(0);
    portfolioRafId = requestAnimationFrame(stepLoop);
  }

  jinxUI.setModoPortafolio = setModoPortafolio;
  jinxUI.renderDemoAt = renderDemoAt;
  jinxUI.iniciarDemoPortafolio = iniciarDemoPortafolio;
  jinxUI.detenerDemoPortafolio = detenerDemoPortafolio;

  if (dom.btnDemoPipeline) {
    dom.btnDemoPipeline.addEventListener('click', () => {
      detenerDemoPortafolio();
      clearDemoTimers();
      jinxUI.addLog('INFO', '--- Demo Pipeline completo (~11s) ---');
      runSimAction('1');
      state.demoTimers.push(setTimeout(() => runSimAction('2'), 1200));
      state.demoTimers.push(setTimeout(() => runSimAction('3rag'), 3100));
      state.demoTimers.push(setTimeout(() => runSimAction('3tool'), 5200));
      state.demoTimers.push(setTimeout(() => runSimAction('4'), 7000));
      state.demoTimers.push(setTimeout(() => runSimAction('5'), 9800));
    });
  }

  if (dom.btnDemoPortfolio) {
    dom.btnDemoPortfolio.addEventListener('click', () => {
      iniciarDemoPortafolio({ loop: true });
    });
  }

  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get('demo') === 'portfolio') {
    const isWide = urlParams.get('layout') === 'wide';
    if (urlParams.get('manual') === '1') {
      setModoPortafolio(true, isWide);
      renderDemoAt(0);
    } else {
      iniciarDemoPortafolio({ loop: urlParams.get('loop') !== '0', wide: isWide });
    }
  }
})();

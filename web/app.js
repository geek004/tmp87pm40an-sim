let running = false;
let runTimer = null;
let firmwareLoaded = false;
let selectedPinNum = 9; // Default Pin 9 (P00 / K1_VALVE)
let selectedRelayKey = "K1_VALVE";
let selectedStageIdx = 0;
let lastState = null;
let activeView = "overview";
let sdipInitialized = false;
let wfRafPending = false;

// Waveform state
let wfZoom = 1.0;
let wfScrollPct = 100;
let wfTrigger = "none";
let wfCursorSampleIdx = null;
const wfVisible = { D0: true, D1: true, D2: true, D3: true, D4: true, D5: true, A0: true };

const WF_CHANNELS = [
  { key: "D0", src: "P0.0", name: "D0 P0.0 K1_VALVE", color: "#22c55e", type: "dig", fn: (s) => (s.p0 & 0x01) ? 1 : 0 },
  { key: "D1", src: "P0.1", name: "D1 P0.1 K2_CW", color: "#3b82f6", type: "dig", fn: (s) => (s.p0 & 0x02) ? 1 : 0 },
  { key: "D2", src: "P0.2", name: "D2 P0.2 K3_CCW", color: "#a855f7", type: "dig", fn: (s) => (s.p0 & 0x04) ? 1 : 0 },
  { key: "D3", src: "P0.3", name: "D3 P0.3 K4_PUMP", color: "#eab308", type: "dig", fn: (s) => (s.p0 & 0x08) ? 1 : 0 },
  { key: "D4", src: "P1.0", name: "D4 P1.0 START(n)", color: "#38bdf8", type: "dig", fn: (s) => (s.p1 & 0x01) ? 1 : 0 },
  { key: "D5", src: "P4.7", name: "D5 P4.7 HB_LED", color: "#4ade80", type: "dig", fn: (s) => (s.p4 & 0x80) ? 1 : 0 },
  { key: "A0", src: "AIN0", name: "A0 AIN0 (0-5V)", color: "#eab308", type: "ana", fn: (s) => s.ain0_v },
];

const SEG_DECODE = {
  0x3F: "0", 0x06: "1", 0x5B: "2", 0x4F: "3", 0x66: "4",
  0x6D: "S", 0x7D: "6", 0x07: "7", 0x7F: "8", 0x6F: "9",
  0x73: "P", 0x71: "F", 0x3E: "U", 0x5E: "d", 0x79: "E",
};
const PHASE_NAMES = {
  0x3F: "INIT", 0x73: "IDLE", 0x71: "FILL", 0x3E: "WASH", 0x5E: "DRAIN", 0x6D: "SPIN", 0x79: "FINISH",
};

const hex2 = (v) => "0x" + (v & 0xFF).toString(16).toUpperCase().padStart(2, "0");
const hex4 = (v) => "0x" + (v & 0xFFFF).toString(16).toUpperCase().padStart(4, "0");

let useStaticPyodide = window.location.hostname.endsWith("github.io") || window.location.protocol === "file:";

async function api(path, method = "GET", body = null) {
  if (useStaticPyodide) {
    return await window.PyodideSimBridge.call(path, body);
  }
  const opts = { method, headers: { "Content-Type": "application/json" } };
  if (body !== null) opts.body = JSON.stringify(body);
  try {
    const res = await fetch(path, opts);
    if (res.status === 404 || res.status === 405) {
      useStaticPyodide = true;
      return await window.PyodideSimBridge.call(path, body);
    }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "API Error");
    return data;
  } catch (err) {
    if (err instanceof TypeError) {
      useStaticPyodide = true;
      return await window.PyodideSimBridge.call(path, body);
    }
    throw err;
  }
}

function getGlobalExecState(cpu) {
  if (cpu.fault) return { label: "FAULT", cls: "fault" };
  if (cpu.halted) return { label: "HALTED", cls: "fault" };
  if (running) return { label: "RUNNING", cls: "running" };
  return { label: "PAUSED", cls: "paused" };
}

function formatHexDump(start, bytes) {
  const lines = [];
  for (let i = 0; i < bytes.length; i += 16) {
    const row = bytes.slice(i, i + 16);
    const hexPart = row.map((b) => b.toString(16).toUpperCase().padStart(2, "0")).join(" ");
    const ascPart = row.map((b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : ".")).join("");
    lines.push(`${hex4(start + i)}: ${hexPart.padEnd(47, " ")}  |${ascPart}|`);
  }
  return lines.join("\n");
}

function renderPinInspector(pins) {
  const p = pins.find((x) => x.pin === selectedPinNum) || pins[0];
  if (!p) return;
  const badge = document.getElementById("pinConfBadge");
  badge.textContent = p.confidence;
  badge.className = p.confidence === "CONFIRMED" ? "tag-c" : "tag-h";

  document.getElementById("pinInspectorGrid").innerHTML = `
    <div><span>Pin #</span><strong>Pin ${p.pin}</strong></div>
    <div><span>Datasheet</span><strong>${p.ds}</strong></div>
    <div><span>Port</span><strong>${p.port}</strong></div>
    <div><span>Mode</span><strong>${p.mode}</strong></div>
    <div><span>State</span><strong>${p.state_str}</strong></div>
    <div><span>Confidence</span><strong>${p.confidence}</strong></div>
    <div style="grid-column:span 2"><span>Register</span><strong>${p.reg}</strong></div>
    <div style="grid-column:span 2"><span>Destination</span><strong>${p.dest}</strong></div>
  `;
}

function renderSDIP64(pins) {
  if (!sdipInitialized) {
    const leftPins = pins.slice(0, 32);
    const rightPins = pins.slice(32, 64).reverse();

    const makeBtn = (p, side) => {
      const dirChar = p.mode === "OUTPUT" ? "O" : (p.mode === "ANALOG IN" ? "A" : (p.kind === "sys" ? "P" : "I"));
      const ledCls = p.kind === "sys" ? "p-led pwr" : (p.high ? "p-led high" : "p-led");
      const selCls = p.pin === selectedPinNum ? " selected" : "";
      const content = side === "left"
        ? `<span class="p-dir">${dirChar}</span><span>${p.ds}</span><span class="p-num">${p.pin}</span><span class="${ledCls}"></span>`
        : `<span class="${ledCls}"></span><span class="p-num">${p.pin}</span><span>${p.ds}</span><span class="p-dir">${dirChar}</span>`;
      return `<button class="pin-btn${selCls}" data-pin="${p.pin}">${content}</button>`;
    };

    document.getElementById("sdipLeft").innerHTML = leftPins.map((p) => makeBtn(p, "left")).join("");
    document.getElementById("sdipRight").innerHTML = rightPins.map((p) => makeBtn(p, "right")).join("");

    document.querySelectorAll(".pin-btn").forEach((btn) => {
      btn.onclick = () => {
        selectedPinNum = parseInt(btn.dataset.pin, 10);
        if (lastState) {
          renderSDIP64(lastState.pins);
          renderPinInspector(lastState.pins);
        }
      };
    });
    sdipInitialized = true;
    return;
  }

  // Fast in-place update without rebuilding 64 DOM nodes
  const pinMap = new Map(pins.map((p) => [p.pin, p]));
  document.querySelectorAll(".pin-btn").forEach((btn) => {
    const num = parseInt(btn.dataset.pin, 10);
    const p = pinMap.get(num);
    if (!p) return;
    btn.classList.toggle("selected", num === selectedPinNum);
    const dirEl = btn.querySelector(".p-dir");
    if (dirEl) {
      dirEl.textContent = p.mode === "OUTPUT" ? "O" : (p.mode === "ANALOG IN" ? "A" : (p.kind === "sys" ? "P" : "I"));
    }
    const ledEl = btn.querySelector(".p-led");
    if (ledEl) {
      ledEl.className = p.kind === "sys" ? "p-led pwr" : (p.high ? "p-led high" : "p-led");
    }
  });
}

function renderSignalFlow(board) {
  const r = board.relays[selectedRelayKey] || Object.values(board.relays)[0];
  document.getElementById("sfTargetName").textContent = `${selectedRelayKey} (${r.id})`;

  const stages = [
    {
      title: "MCU GPIO",
      sub: r.mcu_pin,
      conf: r.mcu_conf,
      active: r.on,
      detail: `MCU Signal Source: ${r.mcu_pin} [${r.mcu_conf}]. Output latch P0DR bit drives ULN2004A input.`,
    },
    {
      title: "ULN2004A IN",
      sub: r.driver_ic,
      conf: "CONFIRMED",
      active: r.on,
      detail: `Driver Input: ${r.driver_ic} ${r.driver_ch.split("->")[0].trim()} [CONFIRMED on PCB].`,
    },
    {
      title: "ULN2004A OUT",
      sub: "Darlington Sink",
      conf: "CONFIRMED",
      active: r.on,
      detail: `Driver Output: Open-collector Darlington (500mA/50V, COM +12V). State: ${r.on ? "SINKING (ON)" : "OFF"}.`,
    },
    {
      title: "Relay Coil",
      sub: r.on ? "ENERGIZED" : "OFF",
      conf: r.conf,
      active: r.on,
      detail: `Relay ${r.id} (${r.type}) [CONFIRMED]. Coil state: ${r.on ? "ENERGIZED (12V)" : "DE-ENERGIZED (0V)"}.`,
    },
    {
      title: "Contact / Load",
      sub: r.on ? "CLOSED" : "OPEN",
      conf: "HYPOTHETICAL",
      active: r.on,
      detail: `Contact: ${r.on ? "CLOSED" : "OPEN"}. Associated Load: ${r.load} [HYPOTHETICAL trace].`,
    },
  ];

  document.getElementById("signalFlowChain").innerHTML = stages.map((st, idx) => `
    <div class="sf-stage ${st.active ? "active" : ""} ${idx === selectedStageIdx ? "selected" : ""}" data-idx="${idx}">
      <span class="st-title">${st.title}</span>
      <span class="muted">${st.sub}</span><br/>
      <span class="st-conf ${st.conf === "CONFIRMED" ? "tag-c" : "tag-h"}">${st.conf === "CONFIRMED" ? "C" : "H"}</span>
    </div>
  `).join("");

  document.getElementById("signalFlowDetail").textContent = stages[selectedStageIdx]?.detail || "";
  document.querySelectorAll(".sf-stage").forEach((el) => {
    el.onclick = () => {
      selectedStageIdx = parseInt(el.dataset.idx, 10);
      if (lastState) renderSignalFlow(lastState.board);
    };
  });
}

function renderWaveformActivity(peripherals) {
  const stats = peripherals.channel_stats || {};
  const trace = peripherals.trace || [];
  const latest = trace.length ? trace[trace.length - 1] : null;

  const hdr = `<div class="wf-ch-row wf-ch-hdr">
    <span></span><span>CH / SRC</span><span>VALUE</span><span>TR</span><span>LAST t</span><span>STATE</span>
  </div>`;

  const rows = WF_CHANNELS.map((ch) => {
    const st = stats[ch.key] || { transitions: 0, last_time_us: null };
    let valStr = "--";
    if (latest) {
      valStr = ch.type === "ana" ? `${ch.fn(latest).toFixed(2)}V` : (ch.fn(latest) ? "5.0V(1)" : "0.0V(0)");
    }
    const lastT = st.last_time_us !== null ? `${st.last_time_us}µs` : "--";
    const active = st.transitions > 0;
    return `<div class="wf-ch-row">
      <input type="checkbox" class="wf-vis-chk" data-ch="${ch.key}" ${wfVisible[ch.key] ? "checked" : ""} />
      <span style="color:${ch.color}">${ch.key} ${ch.src}</span>
      <strong>${valStr}</strong>
      <span>${st.transitions}</span>
      <span class="muted">${lastT}</span>
      <span class="${active ? "wf-st-act" : "wf-st-stb"}">${active ? "ACTIVE" : "STABLE"}</span>
    </div>`;
  }).join("");

  document.getElementById("wfActivityTable").innerHTML = hdr + rows;
  document.querySelectorAll(".wf-vis-chk").forEach((chk) => {
    chk.onchange = () => {
      wfVisible[chk.dataset.ch] = chk.checked;
      if (lastState) drawWaveformCanvas(lastState.peripherals);
    };
  });
}

function getVisibleTraceSlice(trace) {
  if (trace.length <= 2) return { slice: trace, startIdx: 0 };
  const windowLen = Math.max(8, Math.min(trace.length, Math.round(trace.length / wfZoom)));
  const maxStart = Math.max(0, trace.length - windowLen);
  const startIdx = Math.round((wfScrollPct / 100) * maxStart);
  return { slice: trace.slice(startIdx, startIdx + windowLen), startIdx };
}

function findTriggerIdx(slice) {
  if (wfTrigger === "none" || slice.length < 2) return -1;
  const [chKey, edge] = wfTrigger.split("_");
  const ch = WF_CHANNELS.find((c) => c.key === chKey);
  if (!ch) return -1;
  for (let i = 1; i < slice.length; i++) {
    const prev = ch.fn(slice[i - 1]);
    const curr = ch.fn(slice[i]);
    if (edge === "rise" && prev === 0 && curr === 1) return i;
    if (edge === "fall" && prev === 1 && curr === 0) return i;
  }
  return -1;
}

function renderWaveform(peripherals) {
  renderWaveformActivity(peripherals);
  drawWaveformCanvas(peripherals);
}

function drawWaveformCanvas(peripherals) {
  const trace = peripherals.trace || [];

  const capBtn = document.getElementById("btnWfCapture");
  capBtn.textContent = peripherals.capture_enabled ? "Pause Capture" : "Resume Capture";
  document.getElementById("wfSampleCount").textContent =
    `${trace.length} samples | ${peripherals.capture_enabled ? "CAPTURING" : "CAPTURE PAUSED"}`;

  const canvas = document.getElementById("wfCanvas");
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;
  ctx.fillStyle = "#101215";
  ctx.fillRect(0, 0, W, H);

  const labelW = 135;
  const plotW = W - labelW - 14;
  const { slice } = getVisibleTraceSlice(trace);

  // Grid lines
  ctx.strokeStyle = "#1c2128";
  ctx.lineWidth = 1;
  for (let x = labelW; x < W; x += 80) {
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H - 14); ctx.stroke();
  }

  const visDig = WF_CHANNELS.filter((c) => c.type === "dig" && wfVisible[c.key]);
  const showAna = wfVisible.A0;
  const totalSlots = visDig.length + (showAna ? 1.8 : 0);
  const slotH = totalSlots > 0 ? (H - 22) / totalSlots : 24;

  ctx.font = "10px Consolas, monospace";

  visDig.forEach((ch, idx) => {
    const yTop = 6 + idx * slotH;
    const yHigh = yTop + 4;
    const yMid = yTop + slotH * 0.5;
    const yLow = yTop + slotH - 5;

    ctx.fillStyle = "#94a3b8";
    ctx.fillText(ch.name, 5, yMid + 3);

    // 5V / 2.5V threshold / 0V reference lines
    ctx.strokeStyle = "#1b2028";
    ctx.setLineDash([2, 4]);
    ctx.beginPath(); ctx.moveTo(labelW, yMid); ctx.lineTo(W - 8, yMid); ctx.stroke();
    ctx.setLineDash([]);
    ctx.strokeStyle = "#1f252e";
    ctx.beginPath(); ctx.moveTo(labelW, yLow + 2); ctx.lineTo(W - 8, yLow + 2); ctx.stroke();

    if (slice.length < 2) return;
    ctx.strokeStyle = ch.color;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    slice.forEach((s, i) => {
      const x = labelW + (i / Math.max(1, slice.length - 1)) * plotW;
      const y = ch.fn(s) ? yHigh : yLow;
      if (i === 0) ctx.moveTo(x, y);
      else {
        const prevY = ch.fn(slice[i - 1]) ? yHigh : yLow;
        if (prevY !== y) ctx.lineTo(x, prevY);
        ctx.lineTo(x, y);
      }
    });
    ctx.stroke();
  });

  if (showAna) {
    const aTop = 6 + visDig.length * slotH + 4;
    const aH = H - aTop - 20;
    ctx.fillStyle = "#eab308";
    ctx.fillText("A0 AIN0 (0-5V)", 5, aTop + aH * 0.5);
    ctx.fillStyle = "#64748b";
    ctx.fillText("5V", labelW - 18, aTop + 8);
    ctx.fillText("0V", labelW - 18, aTop + aH);

    ctx.strokeStyle = "#1f252e";
    ctx.beginPath(); ctx.moveTo(labelW, aTop); ctx.lineTo(W - 8, aTop); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(labelW, aTop + aH); ctx.lineTo(W - 8, aTop + aH); ctx.stroke();

    if (slice.length >= 2) {
      ctx.strokeStyle = "#eab308";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      slice.forEach((s, i) => {
        const x = labelW + (i / Math.max(1, slice.length - 1)) * plotW;
        const y = aTop + aH - (s.ain0_v / 5.0) * aH;
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.stroke();
    }
  }

  // Trigger marker
  const trigIdx = findTriggerIdx(slice);
  if (trigIdx >= 0) {
    const tx = labelW + (trigIdx / Math.max(1, slice.length - 1)) * plotW;
    ctx.strokeStyle = "#f97316";
    ctx.lineWidth = 1.2;
    ctx.beginPath(); ctx.moveTo(tx, 0); ctx.lineTo(tx, H - 14); ctx.stroke();
    ctx.fillStyle = "#f97316";
    ctx.fillText("TRIG", tx + 3, 10);
  }

  // Cursor line
  if (wfCursorSampleIdx !== null && wfCursorSampleIdx >= 0 && wfCursorSampleIdx < slice.length) {
    const cx = labelW + (wfCursorSampleIdx / Math.max(1, slice.length - 1)) * plotW;
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(cx, 0); ctx.lineTo(cx, H - 14); ctx.stroke();
    const cs = slice[wfCursorSampleIdx];
    document.getElementById("wfCursorInfo").textContent =
      `Cursor: t=${cs.time_us}µs | cyc=${cs.cycle} | P0=${hex2(cs.p0)} | P1.0=${cs.p1 & 1} | P4.7=${(cs.p4 >> 7) & 1} | AIN0=${cs.ain0_v.toFixed(2)}V`;
  }

  if (slice.length > 0) {
    ctx.fillStyle = "#64748b";
    ctx.fillText(`t0=${slice[0].time_us}µs`, labelW, H - 3);
    ctx.fillText(`t1=${slice[slice.length - 1].time_us}µs (Zoom ${wfZoom}x)`, W - 165, H - 3);
  }
}

function render(state) {
  lastState = state;
  const { cpu, disasm, sfrs, ram_dump, rom_dump, peripherals, board, pins } = state;

  // Global Consistent Execution Status
  const exec = getGlobalExecState(cpu);
  const gBadge = document.getElementById("globalExecStatus");
  gBadge.textContent = exec.label;
  gBadge.className = `exec-badge ${exec.cls}`;
  document.getElementById("ovExec").textContent = exec.label;

  document.getElementById("navPC").textContent = hex4(cpu.pc);
  document.getElementById("navCycles").textContent = cpu.cycles.toLocaleString();
  document.getElementById("navTime").textContent = `${cpu.time_us.toFixed(2)} µs`;

  const segVal = board.display.p3_segments;
  const phaseName = PHASE_NAMES[segVal] || "INIT";
  document.getElementById("ovPhase").textContent = phaseName;
  document.getElementById("mcuPhaseBox").textContent = `PHASE: ${phaseName}`;

  // Left: Input Pin Monitor & CPU Summary
  const p1 = peripherals.ports[1].val;
  const p2 = peripherals.ports[2].val;
  document.getElementById("inputPinList").innerHTML = `
    <div><span>P1.0 (START)</span><strong>${(p1 & 1) ? "HIGH (Released)" : "LOW (Pressed)"}</strong></div>
    <div><span>P1.1 (PROG)</span><strong>${(p1 & 2) ? "HIGH (Released)" : "LOW (Pressed)"}</strong></div>
    <div><span>P2[3:0] (Rotary)</span><strong>0x${(p2 & 0x0F).toString(16).toUpperCase()} (Pos ${board.inputs.rotary_pos})</strong></div>
    <div><span>P60 / AIN0</span><strong>${board.inputs.water_level_v.toFixed(2)} V (ADC ${hex2(peripherals.adc.dr)})</strong></div>
  `;

  document.getElementById("ovPCSP").textContent = `${hex4(cpu.pc)} / ${hex4(cpu.sp)}`;
  document.getElementById("ovOp").textContent = cpu.last_op;
  document.getElementById("ovCyc").textContent = `${cpu.cycles} / ${cpu.time_us.toFixed(2)} µs`;

  const flagsHtml = ["JF", "ZF", "CF", "HF", "SF", "VF"].map(
    (f) => `<span class="flag-pill ${cpu.flags[f] ? "on" : ""}">${f}:${cpu.flags[f] ? 1 : 0}</span>`
  ).join("") +
    `<span class="flag-pill on">RBS:${cpu.flags.RBS}</span>` +
    `<span class="flag-pill ${cpu.imf ? "on" : ""}">IMF:${cpu.imf ? 1 : 0}</span>`;
  document.getElementById("ovFlags").innerHTML = flagsHtml;
  document.getElementById("flagsRow").innerHTML = flagsHtml;

  // Centre: 64-Pin SDIP & Pin Inspector
  renderSDIP64(pins);
  renderPinInspector(pins);

  // Right: Display & Relays & Signal Flow
  document.getElementById("segDisplay").textContent = SEG_DECODE[segVal] || hex2(segVal);
  const hb = Boolean(board.display.p4_digits_leds & 0x80);
  document.getElementById("ledHeartbeat").className = `ind-sq ${hb ? "on-green" : ""}`;
  document.getElementById("ledBuzzer").className = `ind-sq ${board.buzzer ? "on-amber" : ""}`;
  document.getElementById("ledInterlock").className = `ind-sq ${board.interlock_fault ? "on-red" : ""}`;

  document.getElementById("relaysList").innerHTML = Object.entries(board.relays).map(([k, r]) => `
    <div class="relay-row ${r.on ? "active" : ""} ${k === selectedRelayKey ? "selected" : ""}" data-rkey="${k}">
      <div class="relay-top">
        <span>${r.id}: ${r.load}</span>
        <span style="color:${r.on ? "var(--green)" : "var(--muted)"}">${r.on ? "ENERGIZED / CLOSED" : "OFF / OPEN"}</span>
      </div>
      <div class="relay-sub mono">${r.type} | ${r.driver_ic} (${r.driver_ch}) | Src: ${r.mcu_pin} [${r.mcu_conf === "CONFIRMED" ? "C" : "H"}]</div>
    </div>
  `).join("");
  document.querySelectorAll(".relay-row").forEach((el) => {
    el.onclick = () => {
      selectedRelayKey = el.dataset.rkey;
      render(lastState);
    };
  });
  renderSignalFlow(board);

  // Waveform Monitor
  renderWaveform(peripherals);

  // Sync Button Toggle Labels
  const bStart = document.getElementById("btnBoardStart");
  const sOn = Boolean(board.inputs.buttons.START);
  bStart.classList.toggle("pressed", sOn);
  bStart.textContent = `START (P1.0): ${sOn ? "PRESSED" : "REL"}`;

  const bProg = document.getElementById("btnBoardProg");
  const pOn = Boolean(board.inputs.buttons.PROG);
  bProg.classList.toggle("pressed", pOn);
  bProg.textContent = `PROG (P1.1): ${pOn ? "PRESSED" : "REL"}`;

  // Only render secondary tabs when visible (prevents DOM thrashing during Run/Validation)
  if (activeView === "debugger") {
    document.getElementById("regPC").textContent = hex4(cpu.pc);
    document.getElementById("regSP").textContent = hex4(cpu.sp);
    document.getElementById("regIXIY").textContent = `${hex4(cpu.ix)} / ${hex4(cpu.iy)}`;
    document.getElementById("cpuCyclesTime").textContent = `${cpu.cycles.toLocaleString()} / ${cpu.time_us.toFixed(2)} µs`;
    document.getElementById("regsGrid").innerHTML = Object.entries(cpu.regs8)
      .map(([k, v]) => `<div class="reg-cell"><span>${k}</span><span>${hex2(v)}</span></div>`).join("");
    document.getElementById("regs16Grid").innerHTML = Object.entries(cpu.regs16)
      .map(([k, v]) => `<div class="reg-cell"><span>${k}</span><span>${hex4(v)}</span></div>`).join("");

    document.getElementById("disasmView").innerHTML = disasm.map(
      (d) => `<div class="disasm-line ${d.is_pc ? "pc" : ""}">
        <span>${hex4(d.addr)}</span>
        <span class="muted">${d.bytes}</span>
        <span>${d.asm}</span>
      </div>`
    ).join("");
  } else if (activeView === "memory") {
    document.getElementById("sfrTable").innerHTML = sfrs.map(
      (s) => `<div class="sfr-item">
        <span><span class="${s.verified ? "tag-c" : "tag-m"}">${s.verified ? "C" : "M"}</span> ${s.name} (${hex2(s.addr)})</span>
        <strong>${hex2(s.val)}</strong>
      </div>`
    ).join("");
    document.getElementById("ramDump").textContent = formatHexDump(ram_dump.start, ram_dump.bytes);
    document.getElementById("romDump").textContent = formatHexDump(rom_dump.start, rom_dump.bytes);
  } else if (activeView === "peripherals") {
    document.getElementById("periphPanel").innerHTML = [
      `<div class="periph-card"><strong>I/O Ports (56 lines) [Implemented]:</strong><br/>${peripherals.ports.map((p) => `${p.name}:${hex2(p.val)}`).join(" &nbsp; ")}</div>`,
      `<div class="periph-card"><strong>16-bit Timer TC1 [Implemented]:</strong> ${peripherals.tc1.enabled ? "ON" : "OFF"} | CNT=${hex4(peripherals.tc1.cnt)} / TREG1=${hex4(peripherals.tc1.treg)} | IRQs=${peripherals.tc1.irq_count}</div>`,
      `<div class="periph-card"><strong>8-bit Timer TC2 [Implemented]:</strong> ${peripherals.tc2.enabled ? "ON" : "OFF"} | CNT=${hex2(peripherals.tc2.cnt)} / TREG2=${hex2(peripherals.tc2.treg)} | IRQs=${peripherals.tc2.irq_count}</div>`,
      `<div class="periph-card"><strong>8-bit 8-ch ADC [Implemented]:</strong> CH=AIN${peripherals.adc.channel} (${peripherals.adc.channels[peripherals.adc.channel].toFixed(2)}V) | ADCDR=${hex2(peripherals.adc.dr)} | Convs=${peripherals.adc.conv_count}</div>`,
      `<div class="periph-card"><strong>Interrupts [Implemented]:</strong> EIR=${hex2(peripherals.irq.eir)} | IL=${hex2(peripherals.irq.il)}<br/><strong>WDT:</strong> ${peripherals.wdt.status} | <strong>SIO1/2:</strong> ${peripherals.sio.status}</div>`,
    ].join("");

    document.getElementById("eventLog").innerHTML = peripherals.events
      .slice().reverse()
      .map((e) => `<div>[${e.cycle}] <strong>${e.kind}</strong>: ${e.detail}</div>`)
      .join("");
  }
}

async function stepN(count) {
  render(await api("/api/step", "POST", { count }));
}

function startRun() {
  if (running) return;
  running = true;
  document.getElementById("btnRun").disabled = true;
  document.getElementById("btnPause").disabled = false;
  const tick = async () => {
    if (!running) return;
    const speed = parseInt(document.getElementById("selSpeed").value, 10) || 10;
    try { await stepN(speed); } catch (e) { stopRun(); }
    if (running) runTimer = setTimeout(tick, 80);
  };
  tick();
}

function stopRun() {
  running = false;
  if (runTimer) clearTimeout(runTimer);
  document.getElementById("btnRun").disabled = false;
  document.getElementById("btnPause").disabled = true;
}

// Controls
document.getElementById("btnRun").onclick = startRun;
document.getElementById("btnPause").onclick = () => { stopRun(); api("/api/state").then(render); };
document.getElementById("btnStep").onclick = () => { stopRun(); stepN(1); };
document.getElementById("btnStep25").onclick = () => { stopRun(); stepN(25); };
document.getElementById("btnReset").onclick = async () => {
  stopRun();
  render(await api("/api/reset", "POST", {}));
};

// Navigation
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.onclick = async () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    btn.classList.add("active");
    activeView = btn.dataset.view;
    document.getElementById(`view-${activeView}`).classList.add("active");
    if (activeView === "firmware" && !firmwareLoaded) {
      const fw = await api("/api/firmware");
      document.getElementById("asmEditor").value = fw.source;
      firmwareLoaded = true;
    } else if (lastState) {
      render(lastState);
    }
  };
});

// Collapsible Waveform Dock
document.getElementById("btnToggleWaveform").onclick = () => {
  const body = document.getElementById("wfBody");
  body.classList.toggle("collapsed");
  const isCol = body.classList.contains("collapsed");
  document.getElementById("btnToggleWaveform").firstElementChild.innerHTML =
    (isCol ? "&#9654;" : "&#9660;") + " WAVEFORM &amp; LOGIC ANALYZER (LIVE SIMULATOR TRACE)";
};

// Board Controls (Click-to-Toggle so user can latch START/PROG while stepping)
document.getElementById("btnBoardStart").onclick = async () => {
  const next = !(lastState?.board?.inputs?.buttons?.START);
  render(await api("/api/board", "POST", { button: "START", pressed: next }));
};
document.getElementById("btnBoardProg").onclick = async () => {
  const next = !(lastState?.board?.inputs?.buttons?.PROG);
  render(await api("/api/board", "POST", { button: "PROG", pressed: next }));
};

// Diagnostic Test Mode GPIO toggles
document.querySelectorAll(".diag-btn").forEach((btn) => {
  btn.onclick = async () => {
    const port = parseInt(btn.dataset.port, 10);
    const bit = parseInt(btn.dataset.bit, 10);
    render(await api("/api/diag_gpio", "POST", { port, bit }));
  };
});

// Waveform Toolbar Controls
document.getElementById("btnWfCapture").onclick = async () => {
  const next = !(lastState?.peripherals?.capture_enabled ?? true);
  render(await api("/api/waveform", "POST", { action: "capture", enabled: next }));
};
document.getElementById("btnWfClear").onclick = async () => {
  wfCursorSampleIdx = null;
  render(await api("/api/waveform", "POST", { action: "clear" }));
};
document.getElementById("selWfZoom").onchange = (e) => {
  wfZoom = parseFloat(e.target.value);
  if (lastState) drawWaveformCanvas(lastState.peripherals);
};
document.getElementById("selWfTrigger").onchange = (e) => {
  wfTrigger = e.target.value;
  if (lastState) drawWaveformCanvas(lastState.peripherals);
};
document.getElementById("rngWfScroll").oninput = (e) => {
  wfScrollPct = parseInt(e.target.value, 10);
  if (lastState) drawWaveformCanvas(lastState.peripherals);
};
document.getElementById("btnRunValidation").onclick = async (e) => {
  const btn = e.currentTarget;
  btn.disabled = true;
  btn.textContent = "Running...";
  stopRun();
  try {
    const state = await api("/api/validate", "POST", {});
    document.getElementById("rngWater").value = state.board.inputs.water_level_v;
    document.getElementById("lblWater").textContent = `${state.board.inputs.water_level_v.toFixed(2)} V`;
    render(state);
  } finally {
    btn.disabled = false;
    btn.textContent = "Run Validation Scenario";
  }
};
document.getElementById("wfCanvas").onmousemove = (e) => {
  if (!lastState || wfRafPending) return;
  const canvas = e.target;
  const rect = canvas.getBoundingClientRect();
  const x = ((e.clientX - rect.left) / rect.width) * canvas.width;
  const labelW = 135;
  const plotW = canvas.width - labelW - 14;
  const { slice } = getVisibleTraceSlice(lastState.peripherals.trace || []);
  if (slice.length < 2 || x < labelW) return;
  const pct = Math.max(0, Math.min(1, (x - labelW) / plotW));
  wfCursorSampleIdx = Math.round(pct * (slice.length - 1));
  wfRafPending = true;
  requestAnimationFrame(() => {
    wfRafPending = false;
    if (lastState) drawWaveformCanvas(lastState.peripherals);
  });
};

document.getElementById("rngRotary").oninput = async (e) => {
  const val = parseInt(e.target.value, 10);
  document.getElementById("lblRotary").textContent = `POS ${val}`;
  render(await api("/api/board", "POST", { rotary_pos: val }));
};

document.getElementById("rngWater").oninput = async (e) => {
  const val = parseFloat(e.target.value);
  document.getElementById("lblWater").textContent = `${val.toFixed(2)} V`;
  render(await api("/api/board", "POST", { water_level_v: val }));
};

document.getElementById("btnAssemble").onclick = async () => {
  stopRun();
  const src = document.getElementById("asmEditor").value;
  try {
    const state = await api("/api/assemble", "POST", { source: src });
    document.getElementById("asmMsg").textContent = `Assembled OK! Reset PC = ${hex4(state.assemble_info.reset_pc)}`;
    render(state);
  } catch (err) {
    document.getElementById("asmMsg").textContent = `Error: ${err.message}`;
  }
};

api("/api/state").then(render);

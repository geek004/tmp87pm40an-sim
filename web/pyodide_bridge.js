/**
 * Pyodide Static-Hosting Bridge for GitHub Pages.
 * Runs the exact same Python sim/ modules & experimental firmware in WebAssembly
 * when no local server.py backend is present.
 */
(function () {
  let pyodide = null;
  let initPromise = null;

  async function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = () => reject(new Error("Failed to load " + src));
      document.head.appendChild(s);
    });
  }

  async function ensurePyodide() {
    if (pyodide) return pyodide;
    if (initPromise) return initPromise;

    initPromise = (async () => {
      const badge = document.getElementById("globalExecStatus");
      try {
        if (badge) badge.textContent = "LOADING PYODIDE...";

        await loadScript("https://cdn.jsdelivr.net/pyodide/v0.27.2/full/pyodide.js");
        if (badge) badge.textContent = "INIT WASM...";
        pyodide = await window.loadPyodide();

        // Create virtual filesystem directories
        pyodide.FS.mkdirTree("/app/sim");
        pyodide.FS.mkdirTree("/app/firmware");

        if (badge) badge.textContent = "LOADING MCU FILES...";
        const files = [
          "sim/__init__.py",
          "sim/isa.py",
          "sim/memory.py",
          "sim/peripherals.py",
          "sim/cpu.py",
          "sim/assembler.py",
          "sim/board_lg.py",
          "firmware/experimental_wash_test.asm",
        ];

        await Promise.all(
          files.map(async (f) => {
            const res = await fetch("../" + f);
            if (!res.ok) {
              if (f.endsWith("__init__.py")) {
                pyodide.FS.writeFile("/app/" + f, "");
                return;
              }
              throw new Error(`HTTP ${res.status} fetching ${f}`);
            }
            const txt = await res.text();
            pyodide.FS.writeFile("/app/" + f, txt);
          })
        );

      await pyodide.runPythonAsync(`
import sys, json
sys.path.insert(0, "/app")
from sim.assembler import AssemblyError, assemble
from sim.board_lg import LGBoardModel
from sim.cpu import TLCS870CPU
from sim.memory import MemoryMap, RAM_START, ROM_START, SFR_NAMES, VERIFIED_SFRS
from sim.peripherals import PeripheralSubsystem

class BrowserEngine:
    def __init__(self):
        self.mem = MemoryMap()
        self.periph = PeripheralSubsystem(self.mem)
        self.cpu = TLCS870CPU(self.mem, self.periph)
        self.board = LGBoardModel(self.periph)
        with open("/app/firmware/experimental_wash_test.asm", "r", encoding="utf-8") as fp:
            self.source_code = fp.read()
        self.addr_to_line = {}
        self.load_source(self.source_code)

    def load_source(self, source):
        rom, addr_to_line, symbols = assemble(source)
        self.source_code = source
        self.addr_to_line = addr_to_line
        self.mem.clear_rom()
        self.mem.load_rom(rom, ROM_START)
        self.cpu.reset()
        self.board.sync_inputs_to_mcu()
        return {"ok": True, "symbols": len(symbols), "reset_pc": self.cpu.pc}

    def full_state(self):
        sfr_list = []
        for addr in range(0x0000, 0x0040):
            if addr in SFR_NAMES:
                sfr_list.append({
                    "addr": addr,
                    "name": SFR_NAMES[addr],
                    "val": self.mem.read8(addr),
                    "verified": addr in VERIFIED_SFRS,
                })
        return {
            "mcu": {"part": "Toshiba TMP87PM40AN", "family": "TLCS-870 (8-bit)", "package": "SDIP-64", "clock_hz": self.cpu.CLOCK_HZ},
            "cpu": self.cpu.snapshot(),
            "disasm": self.cpu.disassemble_window(self.cpu.pc, 14),
            "peripherals": self.periph.snapshot(),
            "board": self.board.read_outputs_from_mcu(),
            "pins": self.board.build_64pin_map(),
            "sfrs": sfr_list,
            "ram_dump": {"start": RAM_START, "bytes": self.mem.dump_region(RAM_START, 160)},
            "rom_dump": {"start": self.cpu.pc & 0xFFF0, "bytes": self.mem.dump_region(self.cpu.pc & 0xFFF0, 64)},
            "current_line": self.addr_to_line.get(self.cpu.pc),
        }

    def handle(self, path, body_json):
        data = json.loads(body_json) if body_json else {}
        if path == "/api/state":
            return json.dumps(self.full_state())
        if path == "/api/firmware":
            return json.dumps({"source": self.source_code})
        if path == "/api/step":
            count = max(1, min(5000, int(data.get("count", 1))))
            for _ in range(count):
                self.cpu.step()
                if self.cpu.fault:
                    break
            return json.dumps(self.full_state())
        if path == "/api/reset":
            self.cpu.reset()
            self.board.sync_inputs_to_mcu()
            return json.dumps(self.full_state())
        if path == "/api/assemble":
            res = self.load_source(data.get("source", ""))
            st = self.full_state()
            st["assemble_info"] = res
            return json.dumps(st)
        if path == "/api/board":
            if "button" in data:
                self.board.set_button(data["button"], bool(data.get("pressed", False)))
            if "rotary_pos" in data:
                self.board.set_rotary(int(data["rotary_pos"]))
            if "water_level_v" in data:
                self.board.set_water_level_volts(float(data["water_level_v"]))
            self.periph.record_sample(self.cpu.cycles)
            return json.dumps(self.full_state())
        if path == "/api/waveform":
            action = data.get("action")
            if action == "clear":
                self.periph.clear_trace()
            elif action == "capture":
                self.periph.capture_enabled = bool(data.get("enabled", True))
            return json.dumps(self.full_state())
        if path == "/api/diag_gpio":
            port = int(data.get("port", 0))
            bit = int(data.get("bit", 0))
            if port in (0, 4) and 0 <= bit < 8:
                self.periph.port_dir[port] |= (1 << bit)
                self.periph.port_out[port] ^= (1 << bit)
                val = bool(self.periph.port_out[port] & (1 << bit))
                self.periph._log_event("DIAG", f"Test toggle P{port}.{bit} -> {'1' if val else '0'}", self.cpu.cycles)
                self.periph.record_sample(self.cpu.cycles, force=True)
            return json.dumps(self.full_state())
        if path == "/api/validate":
            self.cpu.reset()
            self.board.set_button("START", False)
            self.board.set_button("PROG", False)
            self.board.set_water_level_volts(0.8)
            self.board.sync_inputs_to_mcu()
            self.periph.capture_enabled = True
            self.periph.record_sample(self.cpu.cycles, force=True)
            for _ in range(40): self.cpu.step()
            self.board.set_button("START", True)
            self.periph.record_sample(self.cpu.cycles, force=True)
            for _ in range(40): self.cpu.step()
            self.board.set_button("START", False)
            self.periph.record_sample(self.cpu.cycles, force=True)
            for _ in range(20): self.cpu.step()
            self.board.set_water_level_volts(3.5)
            self.periph.record_sample(self.cpu.cycles, force=True)
            for _ in range(100): self.cpu.step()
            return json.dumps(self.full_state())
        raise ValueError("Unknown endpoint: " + path)

BROWSER_ENGINE = BrowserEngine()
      `);
      return pyodide;
      } catch (err) {
        if (badge) {
          badge.textContent = "BOOT ERR: " + err.message;
          badge.className = "exec-badge fault";
        }
        throw err;
      }
    })();

    return initPromise;
  }

  window.PyodideSimBridge = {
    async call(path, body) {
      const py = await ensurePyodide();
      py.globals.set("_req_path", path);
      py.globals.set("_req_body", body ? JSON.stringify(body) : "");
      const out = await py.runPythonAsync(`BROWSER_ENGINE.handle(_req_path, _req_body)`);
      return JSON.parse(out);
    },
  };
})();

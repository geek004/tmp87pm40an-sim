"""
HTTP Server & Simulation Controller for Toshiba TMP87PM40AN + LG 6870ER9001A-0.
Uses Python standard library only (http.server, json, pathlib).
"""

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from sim.assembler import AssemblyError, assemble
from sim.board_lg import LGBoardModel
from sim.cpu import TLCS870CPU
from sim.memory import MemoryMap, RAM_START, ROM_START, SFR_NAMES, VERIFIED_SFRS
from sim.peripherals import PeripheralSubsystem

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
DEFAULT_FW_PATH = ROOT_DIR / "firmware" / "experimental_wash_test.asm"


class SimulatorEngine:
    def __init__(self) -> None:
        self.mem = MemoryMap()
        self.periph = PeripheralSubsystem(self.mem)
        self.cpu = TLCS870CPU(self.mem, self.periph)
        self.board = LGBoardModel(self.periph)
        self.source_code = DEFAULT_FW_PATH.read_text(encoding="utf-8")
        self.addr_to_line: Dict[int, int] = {}
        self.load_source(self.source_code)

    def load_source(self, source: str) -> Dict[str, Any]:
        rom, addr_to_line, symbols = assemble(source)
        self.source_code = source
        self.addr_to_line = addr_to_line
        self.mem.clear_rom()
        self.mem.load_rom(rom, ROM_START)
        self.cpu.reset()
        self.board.sync_inputs_to_mcu()
        return {"ok": True, "symbols": len(symbols), "reset_pc": self.cpu.pc}

    def full_state(self, mem_addr: int = 0x0040) -> Dict[str, Any]:
        disasm_start = max(ROM_START, (self.cpu.pc - 8)) if self.cpu.pc >= ROM_START else self.cpu.pc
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
            "mcu": {
                "part": "Toshiba TMP87PM40AN",
                "family": "TLCS-870 (8-bit)",
                "package": "SDIP-64",
                "clock_hz": self.cpu.CLOCK_HZ,
            },
            "cpu": self.cpu.snapshot(),
            "disasm": self.cpu.disassemble_window(self.cpu.pc, 14),
            "peripherals": self.periph.snapshot(),
            "board": self.board.read_outputs_from_mcu(),
            "pins": self.board.build_64pin_map(),
            "sfrs": sfr_list,
            "ram_dump": {
                "start": RAM_START,
                "bytes": self.mem.dump_region(RAM_START, 160),  # Register banks + vars
            },
            "rom_dump": {
                "start": self.cpu.pc & 0xFFF0,
                "bytes": self.mem.dump_region(self.cpu.pc & 0xFFF0, 64),
            },
            "current_line": self.addr_to_line.get(self.cpu.pc),
        }


ENGINE = SimulatorEngine()


class SimHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        if self.path == "/api/state":
            self._send_json(200, ENGINE.full_state())
            return
        if self.path == "/api/firmware":
            self._send_json(200, {"source": ENGINE.source_code})
            return
        super().do_GET()

    def do_POST(self) -> None:
        try:
            data = self._read_json()
            if self.path == "/api/step":
                count = max(1, min(5000, int(data.get("count", 1))))
                for _ in range(count):
                    ENGINE.cpu.step()
                    if ENGINE.cpu.fault:
                        break
                self._send_json(200, ENGINE.full_state())
                return

            if self.path == "/api/reset":
                ENGINE.cpu.reset()
                ENGINE.board.sync_inputs_to_mcu()
                self._send_json(200, ENGINE.full_state())
                return

            if self.path == "/api/assemble":
                source = data.get("source", "")
                res = ENGINE.load_source(source)
                state = ENGINE.full_state()
                state["assemble_info"] = res
                self._send_json(200, state)
                return

            if self.path == "/api/board":
                if "button" in data:
                    ENGINE.board.set_button(data["button"], bool(data.get("pressed", False)))
                if "rotary_pos" in data:
                    ENGINE.board.set_rotary(int(data["rotary_pos"]))
                if "water_level_v" in data:
                    ENGINE.board.set_water_level_volts(float(data["water_level_v"]))
                ENGINE.periph.record_sample(ENGINE.cpu.cycles)
                self._send_json(200, ENGINE.full_state())
                return

            if self.path == "/api/waveform":
                action = data.get("action")
                if action == "clear":
                    ENGINE.periph.clear_trace()
                elif action == "capture":
                    ENGINE.periph.capture_enabled = bool(data.get("enabled", True))
                self._send_json(200, ENGINE.full_state())
                return

            if self.path == "/api/diag_gpio":
                port = int(data.get("port", 0))
                bit = int(data.get("bit", 0))
                if port in (0, 4) and 0 <= bit < 8:
                    ENGINE.periph.port_dir[port] |= (1 << bit)
                    ENGINE.periph.port_out[port] ^= (1 << bit)
                    val = bool(ENGINE.periph.port_out[port] & (1 << bit))
                    ENGINE.periph._log_event("DIAG", f"Test toggle P{port}.{bit} -> {'1' if val else '0'}", ENGINE.cpu.cycles)
                    ENGINE.periph.record_sample(ENGINE.cpu.cycles, force=True)
                self._send_json(200, ENGINE.full_state())
                return

            if self.path == "/api/validate":
                # Repeatable 9-step validation scenario on real emulator
                ENGINE.cpu.reset()
                ENGINE.board.set_button("START", False)
                ENGINE.board.set_button("PROG", False)
                ENGINE.board.set_water_level_volts(0.8)
                ENGINE.board.sync_inputs_to_mcu()
                ENGINE.periph.capture_enabled = True
                ENGINE.periph.record_sample(ENGINE.cpu.cycles, force=True)
                for _ in range(40):
                    ENGINE.cpu.step()
                # Step 3-5: Press START -> observe P1.0=0 -> firmware activates K1_VALVE (P0.0=1)
                ENGINE.board.set_button("START", True)
                ENGINE.periph.record_sample(ENGINE.cpu.cycles, force=True)
                for _ in range(40):
                    ENGINE.cpu.step()
                ENGINE.board.set_button("START", False)
                ENGINE.periph.record_sample(ENGINE.cpu.cycles, force=True)
                for _ in range(20):
                    ENGINE.cpu.step()
                # Step 8-9: Change AIN0 to 3.50V -> ADC converts -> firmware enters WASH (P0.1=1)
                ENGINE.board.set_water_level_volts(3.5)
                ENGINE.periph.record_sample(ENGINE.cpu.cycles, force=True)
                for _ in range(100):
                    ENGINE.cpu.step()
                self._send_json(200, ENGINE.full_state())
                return

            self._send_json(404, {"error": "Unknown API endpoint"})
        except AssemblyError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def log_message(self, format: str, *args) -> None:
        pass  # Keep console clean


def main() -> None:
    port = int(os.environ.get("PORT", "8740"))
    server = ThreadingHTTPServer(("127.0.0.1", port), SimHandler)
    print(f"TMP87PM40AN Simulator running at http://127.0.0.1:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()

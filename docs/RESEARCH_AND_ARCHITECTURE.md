# TMP87PM40AN Simulation Research & Architecture Report

## 1. Research: Simulation Approach Comparison (Task 1)

This project requires simulating the **original Toshiba TMP87PM40AN** (8-bit TLCS-870, SDIP-64, 32 KB OTP, 1 KB RAM, 8 MHz) from the **LG 6870ER9001A-0 "LUNA-PJT" (2004.05.14)** washing machine control board.

| Criterion | MAME `tlcs870` Core (`src/devices/cpu/tlcs870`) | Toshiba `RTE870` Legacy Tools | Custom Python TLCS-870 Simulator (Recommended) |
|---|---|---|---|
| **TMP87PM40AN Compatibility** | Partial: MAME implements TLCS-870/C/X CPU cores (e.g. for SNK Hyper NeoGeo 64). Note: base **TLCS-870** (412 instructions) and **TLCS-870/C** (731 instructions) are **not binary-compatible**. | Historical: Toshiba's RTE870/C in-circuit emulator supported TLCS-870 devices via target pods, but requires obsolete hardware and Windows 2000/XP software. | **High**: Tailored directly to TMP87PM40AN memory map (`0000H–003FH` SFR, `0040H–043FH` RAM, `8000H–FFFFH` 32 KB OTP) and peripherals. |
| **Instruction-Set Coverage** | High for TLCS-870/C/X opcodes in C++. | Full (native silicon/ICE). | Modular core covering data transfer, ALU, bit ops, branches, calls, interrupts, and cycle accounting. |
| **Peripheral Support** | Board-specific in MAME; TMP87PM40AN timers/ADC/56-pin I/O are not bundled as a standalone washer board. | Full via hardware pod. | Progressive, transparent models: GPIO (56 lines), 8-bit/16-bit timers, 8-ch 8-bit ADC, IRQ controller, WDT, SIO stubs. |
| **Implementation Difficulty** | High (C++ MAME build system + custom machine driver). | Infeasible (obsolete hardware unavailable). | Moderate & clean (Python backend + HTTP/Web debugger UI). |
| **Academic Demonstration** | Poor for step-by-step teaching (arcade-oriented). | Poor (cannot run in browser/lab PC without hardware). | **Excellent**: Live register/flag/RAM/ROM/SFR inspection, single-stepping, and board-level `[C]`/`[H]` visualization. |

### Recommendation
Build a **custom Python TLCS-870 emulator + integrated two-pass assembler + web-based embedded debugger** connected to a clearly separated **LG 6870ER9001A-0 board model**.

---

## 2. Verified Specifications vs. Model Assumptions (Honesty Boundary)

### Datasheet-Verified (`[C]`)
- **CPU**: Toshiba `TMP87PM40AN`, 8-bit **TLCS-870** core, SDIP-64 (1.778 mm pitch).
- **Clock**: Max 8 MHz (min instruction cycle 0.5 µs = 4 clock cycles at 8 MHz).
- **Voltage**: 4.5–6.0 V at 8 MHz (2.7–6.0 V at 4.2 MHz max).
- **Memory Map**:
  - `0000H–003FH`: Special Function Registers (SFRs), including `P0DR` (`0000H`), `P1DR` (`0001H`), `P2DR` (`0002H`), `P3DR` (`0003H`), `PSW` (`003FH`).
  - `0040H–043FH`: 1 KB Internal RAM (including 16 register banks × 8 bytes at `0040H–00BFH`).
  - `8000H–FFFFH`: 32 KB OTP Program ROM (`FFE0H–FFFFH` Interrupt Vector Table, `FFFEH–FFFFH` Reset Vector).
- **CPU Registers**: 8-bit `W, A, B, C, D, E, H, L` (pairs `WA, BC, DE, HL`), 16-bit `IX, IY, SP, PC`, `PSW` (`JF, ZF, CF, HF, SF, VF, RBS`).
- **Peripherals**: 56 I/O lines (`P0–P7`), 8-bit 8-channel ADC (`AIN0–AIN7` on `P60–P67`), 8-bit & 16-bit timers (`TC1–TC4`), 2× synchronous SIO (`SCK1/SI1/SO1`, `SCK2/SI2/SO2`), Watchdog Timer.

### Model / Symbolic Assumptions (Pending Full Datasheet / PCB Continuity Trace)
- **Internal SFR Offsets (`0004H–003EH`)**: Where exact byte offsets for `P4–P7`, `ADCCR/ADCDR`, `TC1–TC4`, `WDTCR`, `EIR/IL`, and `SIO1/2` are not in the attached project PDF, this simulator uses a documented symbolic SFR map within `0000H–003EH` (clearly marked in `sim/memory.py`).
- **Instruction Encodings**: Because Toshiba's complete 412-instruction binary matrix is not in the PDF, the CPU core and assembler share a clean, deterministic TLCS-870-compatible binary encoding table (marked as *Simulator ISA Encoding*).
- **LG Board Pin-to-Component Traces (`[H]`)**: As stated in Section 5 of the Batna 2 PDF, copper traces were not probed by continuity. Therefore, port-to-peripheral wiring on the LG 6870ER9001A-0 board is explicitly tagged `[H]` (Hypothetical), while observed components (TMP87PM40AN, 2× ULN2004A, 5 relays, 4-digit 7-seg display, LEDs, 8 buttons, rotary selector) are tagged `[C]` (Confirmed).

---

## 3. Peripheral Implementation Status (Task 2C)

| Peripheral | Status | Details |
|---|---|---|
| **Digital I/O Ports (`P0–P7`, 56 lines)** | **Implemented** | Read/write data latches, direction control (`CR`), external stimulus & board binding. |
| **Interrupt Controller** | **Implemented** | `IMF` master enable, `EIR` enable mask, `IL` pending flags, IVT dispatch (`FFE0H–FFFFH`). |
| **8-bit & 16-bit Timers (`TC1` 16-bit, `TC2` 8-bit)** | **Implemented** | Cycle-accurate prescaler, compare/reload register, overflow/match IRQ generation. |
| **8-bit 8-ch ADC (`AIN0–AIN7`)** | **Implemented** | Channel selection (`0–7`), conversion cycle delay, 8-bit result in `ADCDR`, EOC flag/IRQ. |
| **Watchdog Timer (`WDT`)** | **Partially Implemented** | Cycle countdown & software kick/clear; triggers MCU reset on timeout. |
| **2× Synchronous SIO (`SIO1`, `SIO2`)** | **Not Yet Supported (Stub)** | Control/buffer registers mapped in SFR space; no serial bit-shifting (unused on LG board). |

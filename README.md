# Toshiba TMP87PM40AN (TLCS-870) Simulator & LG 6870ER9001A-0 Board Model

Academic reverse-engineering simulation project for **Batna 2 University (CEESE)**:
- **Target MCU**: Toshiba `TMP87PM40AN` (8-bit TLCS-870, SDIP-64, 32 KB OTP, 1 KB RAM, 8 MHz)
- **Target Board**: LG Electronics `6870ER9001A-0` ("LUNA-PJT", `2004.05.14`)

## Features

- **5-Tab Embedded Debugger UI**:
  1. **Live MCU & LG Board**: Interactive **SDIP-64 `TOSHIBA TMP87PM40AN`** chip diagram in the center with live pin states, connected between **Inputs/Sensors** (left) and **ULN2004A / 5 Relays / 7-Segment Display** (right).
  2. **CPU & Disassembly**: `PC`, `SP`, `IX`, `IY`, 8-bit/16-bit register banks, `PSW` flags, cycle/time counter, and live disassembly.
  3. **Memory & SFRs**: `0000H–003FH` SFRs (`[C]` verified vs `[M]` model), `0040H–043FH` 1 KB RAM, `8000H–FFFFH` 32 KB OTP ROM.
  4. **Peripherals & Events**: 56-line GPIO (`P0–P7`), 16-bit `TC1`, 8-bit `TC2`, 8-bit 8-ch ADC (`AIN0–AIN7`), Interrupt Controller, WDT (partial), SIO1/2 (stubbed).
  5. **Firmware Editor (ASM)**: Edit and assemble TLCS-870 assembly directly into the 32 KB OTP ROM.
- **Zero external dependencies**: Runs on Python 3.10+ standard library.

## Quick Start

```powershell
git clone https://github.com/geek004/tmp87pm40an-sim.git
cd tmp87pm40an-sim
python server.py
```

Open **http://127.0.0.1:8740** in your browser.

## Run Tests

```powershell
python -m unittest tests/test_simulator.py -v
```

## Push to GitHub (`https://github.com/geek004`)

1. Create a new empty repository named `tmp87pm40an-sim` on GitHub under `https://github.com/geek004`.
2. Run from `C:\Users\engin\.gemini\antigravity\scratch\tmp87pm40an-sim`:

```powershell
git init
git add .
git commit -m "Initial release: Toshiba TMP87PM40AN TLCS-870 simulator and LG 6870ER9001A-0 board UI"
git branch -M main
git remote add origin https://github.com/geek004/tmp87pm40an-sim.git
git push -u origin main
```

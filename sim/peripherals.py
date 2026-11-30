"""
Peripheral subsystem for Toshiba TMP87PM40AN (TLCS-870).

Implementation Status Matrix (Task 2C):
  - Digital I/O Ports (P0-P7, 56 lines) : Implemented
  - Interrupt Controller (EIR, IL, IVT) : Implemented
  - 16-bit Timer TC1 & 8-bit Timer TC2  : Implemented
  - 8-bit 8-ch ADC (AIN0-AIN7)          : Implemented
  - Watchdog Timer (WDT)                : Partially Implemented
  - Synchronous SIO1 & SIO2             : Stubbed (Not Yet Supported)
"""

from typing import Dict, List, Optional
from sim.memory import MemoryMap, SFR

# Interrupt Vector Table mapping (0xFFE0 - 0xFFFF)
# Bit index in EIR/IL -> (IRQ Name, Vector Address)
IRQ_TABLE = {
    0: ("INT0", 0xFFF0),    # External Interrupt 0 (P10)
    1: ("INTTC1", 0xFFF2),  # 16-bit Timer/Counter 1 Match
    2: ("INTTC2", 0xFFF4),  # 8-bit Timer/Counter 2 Match
    3: ("INTADC", 0xFFF6),  # ADC End of Conversion
    4: ("INT1", 0xFFF8),    # External Interrupt 1 (P11)
    5: ("INTSIO1", 0xFFFA), # SIO1 (Stub)
    6: ("INTSIO2", 0xFFFC), # SIO2 (Stub)
}


class PeripheralSubsystem:
    """Manages all on-chip TMP87PM40AN peripherals and SFR hooks."""

    def __init__(self, mem: MemoryMap) -> None:
        self.mem = mem

        # I/O Ports P0..P7 (8 ports x 8 bits; 56 I/O lines used on SDIP-64)
        self.port_out = [0x00] * 8
        self.port_dir = [0x00] * 8  # 0 = input, 1 = output
        self.port_ext_in = [0xFF] * 8  # External pin levels (default pulled-up high)

        # Interrupt Controller
        self.eir = 0x00
        self.il = 0x00

        # 16-bit Timer TC1
        self.tc1_cr = 0x00
        self.tc1_treg = 0x0000
        self.tc1_cnt = 0x0000
        self.tc1_prescale_acc = 0
        self.tc1_irq_count = 0

        # 8-bit Timer TC2
        self.tc2_cr = 0x00
        self.tc2_treg = 0x00
        self.tc2_cnt = 0x00
        self.tc2_prescale_acc = 0
        self.tc2_irq_count = 0

        # 8-bit 8-channel ADC (AIN0..AIN7)
        self.adc_cr = 0x00
        self.adc_dr = 0x00
        self.adc_channels = [0.0] * 8  # 0.0V to 5.0V
        self.adc_busy = False
        self.adc_cycles_left = 0
        self.adc_conv_count = 0

        # Watchdog Timer (Partially Implemented)
        self.wdt_cr1 = 0x00
        self.wdt_counter = 0
        self.wdt_timeout_cycles = 65536
        self.wdt_reset_triggered = False

        # SIO1 / SIO2 (Stubbed)
        self.sio1_cr = 0x00
        self.sio1_buf = 0x00
        self.sio2_cr = 0x00
        self.sio2_buf = 0x00

        # Event log for timeline inspection
        self.events: List[Dict] = []

        # Real-time waveform trace buffer (sampled on actual CPU steps/events)
        self.trace_samples: List[Dict] = []
        self._last_sample_cycle = -1
        self.current_cycle = 0
        self.capture_enabled = True
        self.channel_stats: Dict[str, Dict] = self._init_channel_stats()

        self._register_hooks()

    @staticmethod
    def _init_channel_stats() -> Dict[str, Dict]:
        keys = ["D0", "D1", "D2", "D3", "D4", "D5", "A0"]
        return {
            k: {"transitions": 0, "last_cycle": None, "last_time_us": None, "last_val": None}
            for k in keys
        }

    def _register_hooks(self) -> None:
        # Ports P0..P7 Data & Direction
        for p in range(8):
            self.mem.register_sfr_hooks(
                SFR[f"P{p}DR"],
                on_read=lambda addr, port=p: self._read_port(port),
                on_write=lambda addr, val, port=p: self._write_port(port, val),
            )
            self.mem.register_sfr_hooks(
                SFR[f"P{p}CR"],
                on_read=lambda addr, port=p: self.port_dir[port],
                on_write=lambda addr, val, port=p: self._write_port_dir(port, val),
            )

        # TC1 (16-bit)
        self.mem.register_sfr_hooks(
            SFR["TC1CR"],
            on_read=lambda _: self.tc1_cr,
            on_write=lambda _, val: self._write_tc1_cr(val),
        )
        self.mem.register_sfr_hooks(
            SFR["TREG1L"],
            on_read=lambda _: self.tc1_treg & 0xFF,
            on_write=lambda _, val: self._write_treg1_lo(val),
        )
        self.mem.register_sfr_hooks(
            SFR["TREG1H"],
            on_read=lambda _: (self.tc1_treg >> 8) & 0xFF,
            on_write=lambda _, val: self._write_treg1_hi(val),
        )
        self.mem.register_sfr_hooks(
            SFR["TC1CNTL"],
            on_read=lambda _: self.tc1_cnt & 0xFF,
        )
        self.mem.register_sfr_hooks(
            SFR["TC1CNTH"],
            on_read=lambda _: (self.tc1_cnt >> 8) & 0xFF,
        )

        # TC2 (8-bit)
        self.mem.register_sfr_hooks(
            SFR["TC2CR"],
            on_read=lambda _: self.tc2_cr,
            on_write=lambda _, val: self._write_tc2_cr(val),
        )
        self.mem.register_sfr_hooks(
            SFR["TREG2"],
            on_read=lambda _: self.tc2_treg,
            on_write=lambda _, val: self._write_treg2(val),
        )
        self.mem.register_sfr_hooks(
            SFR["TC2CNT"],
            on_read=lambda _: self.tc2_cnt,
        )

        # ADC
        self.mem.register_sfr_hooks(
            SFR["ADCCR"],
            on_read=lambda _: self.adc_cr,
            on_write=lambda _, val: self._write_adc_cr(val),
        )
        self.mem.register_sfr_hooks(
            SFR["ADCDR"],
            on_read=lambda _: self.adc_dr,
        )

        # WDT
        self.mem.register_sfr_hooks(
            SFR["WDTCR1"],
            on_read=lambda _: self.wdt_cr1,
            on_write=lambda _, val: self._write_wdt_cr1(val),
        )
        self.mem.register_sfr_hooks(
            SFR["WDTCR2"],
            on_write=lambda _, val: self._write_wdt_cr2(val),
        )

        # Interrupts
        self.mem.register_sfr_hooks(
            SFR["EIR"],
            on_read=lambda _: self.eir,
            on_write=lambda _, val: self._write_eir(val),
        )
        self.mem.register_sfr_hooks(
            SFR["IL"],
            on_read=lambda _: self.il,
            on_write=lambda _, val: self._write_il(val),
        )

    def reset(self) -> None:
        self.port_out = [0x00] * 8
        self.port_dir = [0x00] * 8
        self.eir = 0x00
        self.il = 0x00
        self.tc1_cr = 0x00
        self.tc1_treg = 0x0000
        self.tc1_cnt = 0x0000
        self.tc1_prescale_acc = 0
        self.tc1_irq_count = 0
        self.tc2_cr = 0x00
        self.tc2_treg = 0x00
        self.tc2_cnt = 0x00
        self.tc2_prescale_acc = 0
        self.tc2_irq_count = 0
        self.adc_cr = 0x00
        self.adc_dr = 0x00
        self.adc_busy = False
        self.adc_cycles_left = 0
        self.adc_conv_count = 0
        self.wdt_cr1 = 0x00
        self.wdt_counter = 0
        self.wdt_reset_triggered = False
        self.events.clear()
        self.clear_trace()

    def clear_trace(self) -> None:
        self.trace_samples.clear()
        self._last_sample_cycle = -1
        self.channel_stats = self._init_channel_stats()
        self.record_sample(self.current_cycle, force=True)

    def _log_event(self, kind: str, detail: str, cycle: int = 0) -> None:
        self.events.append({"cycle": cycle, "kind": kind, "detail": detail})
        if len(self.events) > 80:
            self.events.pop(0)

    # --- Port handlers ---
    def _read_port(self, port: int) -> int:
        # Output bits return latch; input bits return external pin level
        d = self.port_dir[port]
        return (self.port_out[port] & d) | (self.port_ext_in[port] & (~d & 0xFF))

    def _write_port(self, port: int, val: int) -> None:
        old_eff = self._read_port(port)
        self.port_out[port] = val & 0xFF
        new_eff = self._read_port(port)
        if old_eff != new_eff and port in (0, 4):
            self._log_event("GPIO", f"P{port} 0x{old_eff:02X}->0x{new_eff:02X}", self.current_cycle)

    def _write_port_dir(self, port: int, val: int) -> None:
        self.port_dir[port] = val & 0xFF

    def set_pin_input(self, port: int, bit: int, high: bool) -> None:
        old_eff = self._read_port(port)
        if high:
            self.port_ext_in[port] |= (1 << bit)
        else:
            self.port_ext_in[port] &= ~(1 << bit) & 0xFF
        new_eff = self._read_port(port)
        if old_eff != new_eff:
            self._log_event("INPUT", f"P{port}.{bit} -> {'1' if high else '0'}", self.current_cycle)

    def get_pin_state(self, port: int) -> int:
        return self._read_port(port)

    # --- Timer 1 (16-bit) ---
    def _write_tc1_cr(self, val: int) -> None:
        self.tc1_cr = val & 0xFF
        if not (val & 0x01):
            self.tc1_cnt = 0
            self.tc1_prescale_acc = 0

    def _write_treg1_lo(self, val: int) -> None:
        self.tc1_treg = (self.tc1_treg & 0xFF00) | (val & 0xFF)

    def _write_treg1_hi(self, val: int) -> None:
        self.tc1_treg = (self.tc1_treg & 0x00FF) | ((val & 0xFF) << 8)

    # --- Timer 2 (8-bit) ---
    def _write_tc2_cr(self, val: int) -> None:
        self.tc2_cr = val & 0xFF
        if not (val & 0x01):
            self.tc2_cnt = 0
            self.tc2_prescale_acc = 0

    def _write_treg2(self, val: int) -> None:
        self.tc2_treg = val & 0xFF

    # --- ADC ---
    def _write_adc_cr(self, val: int) -> None:
        # Preserve EOC bit4 unless starting new conversion
        start = bool(val & 0x08)
        self.adc_cr = (val & ~0x10) & 0xFF
        if start:
            self.adc_busy = True
            self.adc_cycles_left = 40  # Simulated 40-cycle conversion time (5 us @ 8 MHz)
            self.adc_cr &= ~0x10

    def set_analog_voltage(self, channel: int, volts: float) -> None:
        if 0 <= channel < 8:
            clamped = round(max(0.0, min(5.0, volts)), 2)
            old = self.adc_channels[channel]
            self.adc_channels[channel] = clamped
            if channel == 0 and abs(old - clamped) >= 0.01:
                self._log_event("ANALOG", f"AIN0 {old:.2f}V->{clamped:.2f}V", self.current_cycle)

    # --- Watchdog ---
    def _write_wdt_cr1(self, val: int) -> None:
        self.wdt_cr1 = val & 0xFF
        sel = (val >> 1) & 0x03
        self.wdt_timeout_cycles = [16384, 32768, 65536, 131072][sel]
        self.wdt_counter = 0

    def _write_wdt_cr2(self, val: int) -> None:
        if (val & 0xFF) == 0x4E:
            self.wdt_counter = 0

    # --- Interrupts ---
    def _write_eir(self, val: int) -> None:
        self.eir = val & 0xFF

    def _write_il(self, val: int) -> None:
        # Software can clear pending bits by writing 0
        self.il &= val & 0xFF

    def raise_irq(self, bit: int, cycle: int = 0) -> None:
        if 0 <= bit < 7:
            self.il |= (1 << bit)
            name, _ = IRQ_TABLE[bit]
            self._log_event("IRQ", f"{name} pending", cycle)

    def get_pending_irq(self) -> Optional[tuple[int, str, int]]:
        active = self.eir & self.il
        if not active:
            return None
        for bit in range(7):
            if active & (1 << bit):
                name, vec = IRQ_TABLE[bit]
                return (bit, name, vec)
        return None

    def ack_irq(self, bit: int) -> None:
        self.il &= ~(1 << bit) & 0xFF

    # --- Clock Step ---
    def tick(self, cycles: int, total_cycles: int) -> None:
        # 1. Timer 1 (16-bit)
        if self.tc1_cr & 0x01:
            prescale_sel = (self.tc1_cr >> 2) & 0x03
            div = [1, 16, 256, 1024][prescale_sel]
            self.tc1_prescale_acc += cycles
            while self.tc1_prescale_acc >= div:
                self.tc1_prescale_acc -= div
                self.tc1_cnt = (self.tc1_cnt + 1) & 0xFFFF
                if self.tc1_treg > 0 and self.tc1_cnt >= self.tc1_treg:
                    self.tc1_cnt = 0
                    self.tc1_irq_count += 1
                    if self.tc1_cr & 0x02:
                        self.raise_irq(1, total_cycles)

        # 2. Timer 2 (8-bit)
        if self.tc2_cr & 0x01:
            prescale_sel = (self.tc2_cr >> 2) & 0x03
            div = [1, 16, 256, 1024][prescale_sel]
            self.tc2_prescale_acc += cycles
            while self.tc2_prescale_acc >= div:
                self.tc2_prescale_acc -= div
                self.tc2_cnt = (self.tc2_cnt + 1) & 0xFF
                if self.tc2_treg > 0 and self.tc2_cnt >= self.tc2_treg:
                    self.tc2_cnt = 0
                    self.tc2_irq_count += 1
                    if self.tc2_cr & 0x02:
                        self.raise_irq(2, total_cycles)

        # 3. ADC conversion
        if self.adc_busy:
            self.adc_cycles_left -= cycles
            if self.adc_cycles_left <= 0:
                self.adc_busy = False
                ch = self.adc_cr & 0x07
                v = self.adc_channels[ch]
                self.adc_dr = max(0, min(255, int(round((v / 5.0) * 255.0))))
                self.adc_cr = (self.adc_cr & ~0x08) | 0x10  # Clear START, set EOC
                self.adc_conv_count += 1
                self._log_event("ADC", f"AIN{ch}={v:.2f}V -> 0x{self.adc_dr:02X}", total_cycles)
                if self.adc_cr & 0x20:
                    self.raise_irq(3, total_cycles)

        # 4. Watchdog Timer
        if self.wdt_cr1 & 0x01:
            self.wdt_counter += cycles
            if self.wdt_counter >= self.wdt_timeout_cycles:
                self.wdt_counter = 0
                self.wdt_reset_triggered = True
                self._log_event("WDT", "Watchdog timeout reset!", total_cycles)

        self.current_cycle = total_cycles
        self.record_sample(total_cycles)

    def _update_channel_stats(self, total_cycles: int, vals: Dict[str, float]) -> None:
        t_us = round(total_cycles / 8.0, 2)
        for k, v in vals.items():
            st = self.channel_stats[k]
            if st["last_val"] is not None and st["last_val"] != v:
                st["transitions"] += 1
                st["last_cycle"] = total_cycles
                st["last_time_us"] = t_us
            st["last_val"] = v

    def record_sample(self, total_cycles: int, force: bool = False) -> None:
        """Record actual hardware state sample for the waveform monitor."""
        self.current_cycle = total_cycles
        if not self.capture_enabled and not force:
            return
        p0 = self._read_port(0)
        p1 = self._read_port(1)
        p4 = self._read_port(4)
        ain0 = round(self.adc_channels[0], 2)

        self._update_channel_stats(total_cycles, {
            "D0": 1 if (p0 & 0x01) else 0,
            "D1": 1 if (p0 & 0x02) else 0,
            "D2": 1 if (p0 & 0x04) else 0,
            "D3": 1 if (p0 & 0x08) else 0,
            "D4": 1 if (p1 & 0x01) else 0,
            "D5": 1 if (p4 & 0x80) else 0,
            "A0": ain0,
        })

        if total_cycles == self._last_sample_cycle and self.trace_samples:
            s = self.trace_samples[-1]
        else:
            s = {}
            self.trace_samples.append(s)
            if len(self.trace_samples) > 600:
                self.trace_samples.pop(0)
        self._last_sample_cycle = total_cycles
        s.update({
            "cycle": total_cycles,
            "time_us": round(total_cycles / 8.0, 2),
            "p0": p0,
            "p1": p1,
            "p4": p4,
            "ain0_v": ain0,
            "tc1_irq": self.tc1_irq_count,
            "adc_dr": self.adc_dr,
        })

    def snapshot(self) -> Dict:
        return {
            "ports": [
                {
                    "name": f"P{p}",
                    "dir": self.port_dir[p],
                    "out": self.port_out[p],
                    "in": self.port_ext_in[p],
                    "val": self._read_port(p),
                }
                for p in range(8)
            ],
            "tc1": {
                "cr": self.tc1_cr,
                "treg": self.tc1_treg,
                "cnt": self.tc1_cnt,
                "enabled": bool(self.tc1_cr & 0x01),
                "irq_en": bool(self.tc1_cr & 0x02),
                "irq_count": self.tc1_irq_count,
            },
            "tc2": {
                "cr": self.tc2_cr,
                "treg": self.tc2_treg,
                "cnt": self.tc2_cnt,
                "enabled": bool(self.tc2_cr & 0x01),
                "irq_en": bool(self.tc2_cr & 0x02),
                "irq_count": self.tc2_irq_count,
            },
            "adc": {
                "cr": self.adc_cr,
                "dr": self.adc_dr,
                "channel": self.adc_cr & 0x07,
                "busy": self.adc_busy,
                "eoc": bool(self.adc_cr & 0x10),
                "channels": list(self.adc_channels),
                "conv_count": self.adc_conv_count,
            },
            "wdt": {
                "enabled": bool(self.wdt_cr1 & 0x01),
                "counter": self.wdt_counter,
                "timeout": self.wdt_timeout_cycles,
                "status": "Partially Implemented",
            },
            "sio": {
                "sio1_cr": self.sio1_cr,
                "sio2_cr": self.sio2_cr,
                "status": "Stubbed (Not Yet Supported)",
            },
            "irq": {
                "eir": self.eir,
                "il": self.il,
            },
            "events": list(self.events[-20:]),
            "trace": list(self.trace_samples),
            "capture_enabled": self.capture_enabled,
            "channel_stats": self.channel_stats,
        }

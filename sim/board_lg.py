"""
LG 6870ER9001A-0 "LUNA-PJT" (2004.05.14) Board Interface Model.

Strictly separates:
  [C] Confirmed elements from the Batna 2 University project PDF
  [H] Hypothetical port-to-component wiring (pending PCB copper trace continuity check)
"""

from typing import Dict, List
from sim.peripherals import PeripheralSubsystem


# Explicit [C] / [H] connection table matching Section 5.2 of the project PDF
BOARD_CONNECTIONS = [
    {
        "group": "Inputs [C] -> MCU [H]",
        "component": "Push Buttons SW1-SW7 (+1) [C]",
        "mcu_port": "P1 (P10-P17) [H]",
        "status": "H",
        "note": "8 tactile buttons confirmed [C]; active-low mapping to P1 is hypothetical [H].",
    },
    {
        "group": "Inputs [C] -> MCU [H]",
        "component": "Rotary Program Selector (~12 pos) [C]",
        "mcu_port": "P2 (P20-P23) [H]",
        "status": "H",
        "note": "Half-moon track selector confirmed [C]; 4-bit encoding on P2 is hypothetical [H].",
    },
    {
        "group": "Sensors [H] -> MCU [H]",
        "component": "Pressostat Water Level Sensor [H]",
        "mcu_port": "P60 / AIN0 (Pin 56) [H]",
        "status": "H",
        "note": "4-wire circular pressostat observed in machine [C]; analog conditioning & AIN0 link [H].",
    },
    {
        "group": "MCU [H] -> Drivers [C]",
        "component": "ULN2004A x2 (IC2, IC3) [C]",
        "mcu_port": "P0 (P00-P04) [H]",
        "status": "H",
        "note": "2x ULN2004A confirmed [C]; port P0 routing to IN1..IN5 is hypothetical [H].",
    },
    {
        "group": "Drivers [C] -> Loads [C/H]",
        "component": "5 Relays: NAIS JQ1a-12V x2, OEG OMI-SH-112L x2, SANYOU x1 [C]",
        "mcu_port": "Via ULN2004A -> K1..K5 [H]",
        "status": "H",
        "note": "5 relays confirmed [C]; load assignment (Valve, Motor CW/CCW, Pump, Heater) is [H].",
    },
    {
        "group": "MCU [H] -> Display [C]",
        "component": "4-Digit 7-Segment Display ('18:88') + ~11 LEDs [C]",
        "mcu_port": "P3 (segments) & P4 (digits/LEDs) [H]",
        "status": "H",
        "note": "Display & LEDs confirmed [C]; IC4/IC5 (TC4094B/TD62783A) & P3/P4 wiring are [H].",
    },
    {
        "group": "Power Stage [C]",
        "component": "230V/50Hz Transformer ('DC16V'), 2200uF/35V, EMI Filter [C]",
        "mcu_port": "VDD/VCC (Pin 64) & VSS (Pin 32) [C]",
        "status": "C",
        "note": "Linear 50Hz transformer confirmed [C] (TNY264 & MOC3021 NOT observed on board).",
    },
]


class LGBoardModel:
    """Models the LG 6870ER9001A-0 (LUNA-PJT) hardware connected to the TMP87PM40AN."""

    def __init__(self, periph: PeripheralSubsystem) -> None:
        self.periph = periph

        # User-controlled board inputs
        self.buttons = {
            "START": False,  # P1.0 (active-low when pressed)
            "PROG": False,   # P1.1
            "EXTRA1": False, # P1.2
            "EXTRA2": False, # P1.3
        }
        self.rotary_pos = 1          # 1..12 positions
        self.water_level_v = 0.8     # 0.0V (empty) .. 5.0V (full) -> AIN0

        # Apply initial inputs to MCU pins
        self.sync_inputs_to_mcu()

    def _pin_board_info(self, pin_num: int) -> tuple[str, str]:
        """Return (destination, confidence) using strictly verified vs hypothetical PDF data."""
        if pin_num == 64:
            return ("+5V Logic Supply Rail (Regulated from 230V/50Hz Transformer)", "CONFIRMED")
        if pin_num == 32:
            return ("Digital Ground (VSS/GND)", "CONFIRMED")
        if pin_num in (54, 55):
            return ("ADC Analog Reference (VASS/VAREF)", "CONFIRMED")
        if pin_num == 29:
            return ("IC8 (TO-92) Reset Supervisor / RC Reset", "HYPOTHETICAL")
        if pin_num in (30, 31):
            return ("8 MHz Resonator / Crystal (CRT25)", "HYPOTHETICAL")
        if pin_num == 26:
            return ("OTP Programming VPP/TEST (Unconnected in normal mode)", "CONFIRMED")
        if 9 <= pin_num <= 13:
            k = pin_num - 8
            return (f"ULN2004A (IC2) IN{k} -> Relay K{k}", "HYPOTHETICAL")
        if pin_num == 14:
            return ("ULN2004A (IC2) IN6 -> Buzzer", "HYPOTHETICAL")
        if pin_num == 17:
            return ("Push Button START/STOP (SW1)", "HYPOTHETICAL")
        if pin_num == 18:
            return ("Push Button PROG (SW2)", "HYPOTHETICAL")
        if pin_num in (19, 20):
            return ("Push Buttons EXTRA1/EXTRA2", "HYPOTHETICAL")
        if pin_num in (25, 27, 28):
            return ("Rotary Program Selector (~12 positions)", "HYPOTHETICAL")
        if 33 <= pin_num <= 40:
            return ("4-Digit 7-Segment Display (Segments a-g, dp)", "HYPOTHETICAL")
        if pin_num == 48:
            return ("Status Heartbeat LED (D-HB)", "HYPOTHETICAL")
        if 41 <= pin_num <= 47:
            return ("Display Digit Scan / Status LEDs", "HYPOTHETICAL")
        if pin_num == 56:
            return ("Pressostat Water Level Sensor (via conditioning)", "HYPOTHETICAL")
        return ("Unassigned / Not traced on PCB", "HYPOTHETICAL")

    def build_64pin_map(self) -> List[Dict]:
        """Return all 64 SDIP-64 pins with exact datasheet function and live simulator state."""
        ds_names = {
            1: "P70/A8", 2: "P71/A9", 3: "P72/A10", 4: "P73/A11",
            5: "P74/A12", 6: "P75/A13", 7: "P76/A14", 8: "P77",
            9: "P00/D0", 10: "P01/D1", 11: "P02/D2", 12: "P03/D3",
            13: "P04/D4", 14: "P05/D5", 15: "P06/D6", 16: "P07/D7",
            17: "P10/INT0", 18: "P11/INT1", 19: "P12/TC1/INT2", 20: "P13/DVO/CE",
            21: "P14/PPG/OE", 22: "P15/TC2", 23: "P16", 24: "P17",
            25: "P20/STOP/INT5", 26: "VPP/TEST", 27: "P21/XTIN", 28: "P22/XTOUT",
            29: "RESET", 30: "XIN", 31: "XOUT", 32: "GND/VSS",
            33: "P30", 34: "P31", 35: "P32", 36: "P33",
            37: "P34", 38: "P35", 39: "P36", 40: "P37",
            41: "P40", 42: "P41", 43: "P42/SCK1", 44: "P43/SI1",
            45: "P44/SO1", 46: "P45/SCK2", 47: "P46/SI2", 48: "P47/SO2",
            49: "P50/TC3/INT3", 50: "P51/TC4/INT4", 51: "P52/PWM/PDO", 52: "P53",
            53: "P54", 54: "VASS", 55: "VAREF",
            56: "P60/AIN0/A0", 57: "P61/AIN1/A1", 58: "P62/AIN2/A2", 59: "P63/AIN3/A3",
            60: "P64/AIN4/A4", 61: "P65/AIN5/A5", 62: "P66/AIN6/A6", 63: "P67/AIN7/A7",
            64: "VDD/VCC",
        }
        port_map = {}
        for i in range(8):
            port_map[1 + i] = (7, i)
            port_map[9 + i] = (0, i)
            port_map[17 + i] = (1, i)
            port_map[33 + i] = (3, i)
            port_map[41 + i] = (4, i)
            port_map[56 + i] = (6, i)
        port_map[25] = (2, 0)
        port_map[27] = (2, 1)
        port_map[28] = (2, 2)
        for i in range(5):
            port_map[49 + i] = (5, i)

        pins = []
        for num in range(1, 65):
            ds = ds_names[num]
            dest, conf = self._pin_board_info(num)
            if num in port_map:
                p, bit = port_map[num]
                is_out = bool(self.periph.port_dir[p] & (1 << bit))
                val = bool(self.periph.get_pin_state(p) & (1 << bit))
                mode = "ANALOG IN" if (p == 6 and bit == 0) else ("OUTPUT" if is_out else "INPUT")
                state_str = f"{self.periph.adc_channels[0]:.2f}V (0x{self.periph.adc_dr:02X})" if (p == 6 and bit == 0) else ("HIGH (1)" if val else "LOW (0)")
                reg_str = f"P{p}DR (0x{p:04X}) / P{p}CR (0x{p+8:04X})"
                if p == 6 and bit == 0:
                    reg_str += " / ADCCR, ADCDR"
                pins.append({
                    "pin": num, "ds": ds, "port": f"P{p}.{bit}", "port_idx": p, "bit": bit,
                    "mode": mode, "high": val, "state_str": state_str,
                    "reg": reg_str, "dest": dest, "confidence": conf, "kind": "io",
                })
            else:
                state_str = "+5.0V" if num in (64, 55, 29) else ("0.0V" if num in (32, 54, 26) else "8 MHz")
                pins.append({
                    "pin": num, "ds": ds, "port": "SYSTEM", "port_idx": None, "bit": None,
                    "mode": "POWER/SYS", "high": num in (64, 55, 29), "state_str": state_str,
                    "reg": "N/A (Hardware Pin)", "dest": dest, "confidence": conf, "kind": "sys",
                })
        return pins

    def set_button(self, name: str, pressed: bool) -> None:
        if name in self.buttons:
            self.buttons[name] = pressed
            self.sync_inputs_to_mcu()
            if name == "START" and pressed:
                # Also trigger INT0 if enabled
                self.periph.raise_irq(0)

    def set_rotary(self, pos: int) -> None:
        self.rotary_pos = max(1, min(12, pos))
        self.sync_inputs_to_mcu()

    def set_water_level_volts(self, volts: float) -> None:
        self.water_level_v = max(0.0, min(5.0, volts))
        self.sync_inputs_to_mcu()

    def sync_inputs_to_mcu(self) -> None:
        # P1: active-low buttons (bits 0..3)
        self.periph.set_pin_input(1, 0, not self.buttons["START"])
        self.periph.set_pin_input(1, 1, not self.buttons["PROG"])
        self.periph.set_pin_input(1, 2, not self.buttons["EXTRA1"])
        self.periph.set_pin_input(1, 3, not self.buttons["EXTRA2"])

        # P2: rotary selector 4-bit code (bits 0..3)
        for bit in range(4):
            self.periph.set_pin_input(2, bit, bool(self.rotary_pos & (1 << bit)))

        # AIN0 (P60): pressostat water level analog voltage
        self.periph.set_analog_voltage(0, self.water_level_v)

    def read_outputs_from_mcu(self) -> Dict:
        """Read MCU output ports -> ULN2004A -> Relays & Display/LEDs."""
        p0 = self.periph.get_pin_state(0)
        p3 = self.periph.get_pin_state(3)
        p4 = self.periph.get_pin_state(4)

        # ULN2004A channels driven by P0[4:0] (Hypothetical [H] mapping)
        k1_valve = bool(p0 & 0x01)
        k2_motor_cw = bool(p0 & 0x02)
        k3_motor_ccw = bool(p0 & 0x04)
        k4_pump = bool(p0 & 0x08)
        k5_heater = bool(p0 & 0x10)
        buzzer = bool(p0 & 0x20)

        interlock_fault = k2_motor_cw and k3_motor_ccw

        return {
            "uln2004a_in": p0 & 0x3F,
            "relays": {
                "K1_VALVE": {
                    "on": k1_valve, "id": "K1", "type": "NAIS JQ1a-12V (5A/250V~)",
                    "driver_ic": "IC2 (ULN2004A)", "driver_ch": "IN1 -> OUT1",
                    "mcu_pin": "Pin 9 (P0.0)", "mcu_conf": "HYPOTHETICAL",
                    "load": "Water Inlet Solenoid Valve", "conf": "CONFIRMED",
                },
                "K2_MOTOR_CW": {
                    "on": k2_motor_cw, "id": "K2", "type": "OEG OMI-SH-112L (10A/250V~)",
                    "driver_ic": "IC2 (ULN2004A)", "driver_ch": "IN2 -> OUT2",
                    "mcu_pin": "Pin 10 (P0.1)", "mcu_conf": "HYPOTHETICAL",
                    "load": "Drum Motor (Clockwise)", "conf": "CONFIRMED",
                },
                "K3_MOTOR_CCW": {
                    "on": k3_motor_ccw, "id": "K3", "type": "OEG OMI-SH-112L (10A/250V~)",
                    "driver_ic": "IC2 (ULN2004A)", "driver_ch": "IN3 -> OUT3",
                    "mcu_pin": "Pin 11 (P0.2)", "mcu_conf": "HYPOTHETICAL",
                    "load": "Drum Motor (Counter-CW)", "conf": "CONFIRMED",
                },
                "K4_PUMP": {
                    "on": k4_pump, "id": "K4", "type": "NAIS JQ1a-12V (5A/250V~)",
                    "driver_ic": "IC2 (ULN2004A)", "driver_ch": "IN4 -> OUT4",
                    "mcu_pin": "Pin 12 (P0.3)", "mcu_conf": "HYPOTHETICAL",
                    "load": "Drain Pump (230V AC)", "conf": "CONFIRMED",
                },
                "K5_HEATER": {
                    "on": k5_heater, "id": "K5", "type": "SANYOU (10A/250V~)",
                    "driver_ic": "IC2 (ULN2004A)", "driver_ch": "IN5 -> OUT5",
                    "mcu_pin": "Pin 13 (P0.4)", "mcu_conf": "HYPOTHETICAL",
                    "load": "Heater / Aux Load", "conf": "CONFIRMED",
                },
            },
            "buzzer": buzzer,
            "interlock_fault": interlock_fault,
            "display": {
                "p3_segments": p3,
                "p4_digits_leds": p4,
            },
            "inputs": {
                "buttons": dict(self.buttons),
                "rotary_pos": self.rotary_pos,
                "water_level_v": self.water_level_v,
            },
            "connections": BOARD_CONNECTIONS,
        }

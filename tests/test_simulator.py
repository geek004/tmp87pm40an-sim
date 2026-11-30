"""End-to-end verification tests for the TMP87PM40AN TLCS-870 simulator."""

import unittest
from pathlib import Path

from sim.assembler import assemble
from sim.board_lg import LGBoardModel
from sim.cpu import TLCS870CPU
from sim.memory import MemoryMap, RAM_START, ROM_START
from sim.peripherals import PeripheralSubsystem

FW_PATH = Path(__file__).resolve().parent.parent / "firmware" / "experimental_wash_test.asm"


class TestTMP87PM40ANSimulator(unittest.TestCase):
    def setUp(self) -> None:
        self.mem = MemoryMap()
        self.periph = PeripheralSubsystem(self.mem)
        self.cpu = TLCS870CPU(self.mem, self.periph)
        self.board = LGBoardModel(self.periph)

    def test_memory_map_and_reset_vector(self) -> None:
        src = """
            .ORG 0x8123
        START:
            LD A, #0x5A
            HALT
            .ORG 0xFFFE
            .DW START
        """
        rom, _, _ = assemble(src)
        self.mem.load_rom(rom, ROM_START)
        self.cpu.reset()
        self.assertEqual(self.cpu.pc, 0x8123)
        self.cpu.step()
        self.assertEqual(self.cpu.get_r8(0), 0x5A)
        self.cpu.step()
        self.assertTrue(self.cpu.halted)

    def test_alu_flags_and_stack(self) -> None:
        src = """
            .ORG 0x8000
        MAIN:
            LDW SP, #0x043F
            LD A, #0xFF
            ADD A, #0x01
            PUSH WA
            LD A, #0x00
            POP WA
            HALT
            .ORG 0xFFFE
            .DW MAIN
        """
        rom, _, _ = assemble(src)
        self.mem.load_rom(rom, ROM_START)
        self.cpu.reset()
        for _ in range(7):
            self.cpu.step()
        self.assertTrue(self.cpu.halted)
        self.assertEqual(self.cpu.get_r8(0), 0x00)
        self.assertTrue(self.cpu.get_flag(0x40))  # ZF
        self.assertTrue(self.cpu.get_flag(0x20))  # CF
        self.assertEqual(self.cpu.sp, 0x043F)

    def test_experimental_wash_firmware_full_cycle(self) -> None:
        rom, _, _ = assemble(FW_PATH.read_text(encoding="utf-8"))
        self.mem.load_rom(rom, ROM_START)
        self.cpu.reset()
        self.board.sync_inputs_to_mcu()

        # Run initialization & IDLE loop
        for _ in range(120):
            self.cpu.step()
        self.assertIsNone(self.cpu.fault)
        self.assertEqual(self.mem.read8(0x00C1), 0)  # State = IDLE
        self.assertGreater(self.periph.tc1_irq_count, 0)  # INTTC1 fired
        self.assertGreater(self.mem.read8(0x00C0), 0)  # VAR_TICK incremented by ISR
        self.assertGreater(self.periph.adc_conv_count, 0)  # ADC acquired

        # Press START -> enters FILL (K1_VALVE ON)
        self.board.set_button("START", True)
        for _ in range(80):
            self.cpu.step()
        self.board.set_button("START", False)
        self.assertEqual(self.mem.read8(0x00C1), 1)  # State = FILL
        self.assertTrue(self.board.read_outputs_from_mcu()["relays"]["K1_VALVE"]["on"])

        # Raise water level -> 3.5V -> transitions to WASH
        self.board.set_water_level_volts(3.5)
        for _ in range(120):
            self.cpu.step()
        self.assertEqual(self.mem.read8(0x00C1), 2)  # State = WASH

        # Step through WASH substeps and verify no CW+CCW interlock fault
        for _ in range(250):
            self.cpu.step()
            out = self.board.read_outputs_from_mcu()
            self.assertFalse(out["interlock_fault"])

        # Should be in DRAIN now; lower water level -> 0.5V -> SPIN -> FINISH -> IDLE
        self.board.set_water_level_volts(0.5)
        for _ in range(400):
            self.cpu.step()
        self.assertIsNone(self.cpu.fault)


if __name__ == "__main__":
    unittest.main(verbosity=2)

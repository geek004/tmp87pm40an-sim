"""
Two-pass TLCS-870 Assembler for the TMP87PM40AN Simulator.
"""

import re
from typing import Dict, List, Tuple
from sim.isa import (
    COND_CODES,
    OP_ADD_A_IMM, OP_ADD_A_R, OP_ADDC_A_R, OP_AND_A_IMM, OP_AND_A_R,
    OP_CALL, OP_CCF, OP_CLR_MEM, OP_CLR_R, OP_CMP_A_IMM, OP_CMP_A_R, OP_CMP_MEM_IMM,
    OP_CPL_MEM, OP_DEC_R, OP_DEC_RR, OP_DI, OP_DIV_WA_C, OP_DJNZ_B, OP_DJNZ_C, OP_EI,
    OP_HALT, OP_INC_R, OP_INC_RR, OP_JP, OP_JP_CC, OP_JR, OP_JR_CC,
    OP_LD_HL_R, OP_LD_IXD_R, OP_LD_MEM_IMM, OP_LD_MEM_R, OP_LD_R_HL,
    OP_LD_R_IMM, OP_LD_R_IXD, OP_LD_R_MEM, OP_LD_R_R, OP_LDW_RR_IMM, OP_LDW_RR_RR,
    OP_MUL_WA, OP_NOP, OP_OR_A_IMM, OP_OR_A_R, OP_POP_PSW, OP_POP_RR,
    OP_PUSH_PSW, OP_PUSH_RR, OP_RCF, OP_RET, OP_RETI, OP_ROLC_R, OP_RORC_R,
    OP_SCF, OP_SET_MEM, OP_SET_R, OP_SHLC_R, OP_SHRC_R, OP_SUB_A_IMM, OP_SUB_A_R,
    OP_SUBB_A_R, OP_SWAP_A, OP_SWI, OP_TEST_MEM, OP_TEST_R, OP_XOR_A_IMM, OP_XOR_A_R,
    REG16_NAMES, REG8_NAMES,
)
from sim.memory import ROM_END, ROM_SIZE, ROM_START, SFR

REG8_MAP = {name: i for i, name in enumerate(REG8_NAMES)}
REG16_MAP = {name: i for i, name in enumerate(REG16_NAMES)}


class AssemblyError(Exception):
    pass


def _strip_comment(line: str) -> str:
    in_str = False
    for i, ch in enumerate(line):
        if ch == "'":
            in_str = not in_str
        elif ch == ";" and not in_str:
            return line[:i]
    return line


def _split_operands(s: str) -> List[str]:
    parts = []
    cur = []
    depth = 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _eval_expr(expr: str, symbols: Dict[str, int]) -> int:
    expr = expr.strip()
    if expr.startswith("#"):
        expr = expr[1:].strip()

    # Replace hex suffixes like 8000H or 0FFH
    def repl_hex_h(m: re.Match) -> str:
        return str(int(m.group(1), 16))

    # Replace $hex
    def repl_dollar(m: re.Match) -> str:
        return str(int(m.group(1), 16))

    # Tokenize and resolve identifiers
    tokens = re.findall(r"0x[0-9A-Fa-f]+|0b[01]+|[0-9][0-9A-Fa-f]*[Hh]|\$[0-9A-Fa-f]+|[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[+\-*/()&|^~<>]", expr)
    out_tokens = []
    for tok in tokens:
        if re.fullmatch(r"0x[0-9A-Fa-f]+", tok):
            out_tokens.append(str(int(tok, 16)))
        elif re.fullmatch(r"0b[01]+", tok):
            out_tokens.append(str(int(tok, 2)))
        elif re.fullmatch(r"[0-9][0-9A-Fa-f]*[Hh]", tok):
            out_tokens.append(str(int(tok[:-1], 16)))
        elif re.fullmatch(r"\$[0-9A-Fa-f]+", tok):
            out_tokens.append(str(int(tok[1:], 16)))
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tok):
            up = tok.upper()
            if up in symbols:
                out_tokens.append(str(symbols[up]))
            elif tok in symbols:
                out_tokens.append(str(symbols[tok]))
            else:
                raise AssemblyError(f"Undefined symbol: {tok}")
        else:
            out_tokens.append(tok)

    try:
        return int(eval("".join(out_tokens), {"__builtins__": {}}, {}))
    except Exception as exc:
        raise AssemblyError(f"Invalid expression '{expr}': {exc}") from exc


def assemble(source: str) -> Tuple[bytes, Dict[int, int], Dict[str, int]]:
    """
    Assemble TLCS-870 source into a 32 KB ROM image (0x8000-0xFFFF).
    Returns (rom_bytes, addr_to_line, symbols).
    """
    symbols: Dict[str, int] = dict(SFR)
    lines = source.splitlines()

    parsed: List[Tuple[int, str, str, List[str]]] = []

    for lineno, raw in enumerate(lines, start=1):
        clean = _strip_comment(raw).strip()
        if not clean:
            continue

        # Handle EQU
        m_equ = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s+\.?EQU\s+(.+)$", clean, re.IGNORECASE)
        if m_equ:
            name, val_expr = m_equ.group(1).upper(), m_equ.group(2)
            symbols[name] = _eval_expr(val_expr, symbols)
            continue

        # Handle label:
        while ":" in clean:
            idx = clean.index(":")
            lbl = clean[:idx].strip().upper()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", lbl):
                break
            parsed.append((lineno, "LABEL", lbl, []))
            clean = clean[idx + 1 :].strip()
            if not clean:
                break
        if not clean:
            continue

        parts = clean.split(None, 1)
        mnem = parts[0].upper()
        ops = _split_operands(parts[1]) if len(parts) > 1 else []
        parsed.append((lineno, mnem, clean, ops))

    def run_pass(emit: bool) -> Tuple[bytearray, Dict[int, int]]:
        rom = bytearray([0xFF] * ROM_SIZE)
        addr_to_line: Dict[int, int] = {}
        pc = ROM_START

        def emit_byte(b: int, lineno: int) -> None:
            nonlocal pc
            if emit:
                if pc < ROM_START or pc > ROM_END:
                    raise AssemblyError(f"Line {lineno}: Address 0x{pc:04X} outside 32KB ROM (0x8000-0xFFFF)")
                rom[pc - ROM_START] = b & 0xFF
            pc += 1

        def emit_bytes(bs: List[int], lineno: int) -> None:
            if emit and pc not in addr_to_line:
                addr_to_line[pc] = lineno
            for b in bs:
                emit_byte(b, lineno)

        for lineno, mnem, raw_stmt, ops in parsed:
            if mnem == "LABEL":
                if not emit:
                    symbols[raw_stmt] = pc
                continue

            if mnem in (".ORG", "ORG"):
                pc = _eval_expr(ops[0], symbols)
                continue

            if mnem in (".DB", "DB"):
                for op in ops:
                    emit_bytes([_eval_expr(op, symbols) & 0xFF], lineno)
                continue

            if mnem in (".DW", "DW"):
                for op in ops:
                    w = _eval_expr(op, symbols) & 0xFFFF
                    emit_bytes([w & 0xFF, (w >> 8) & 0xFF], lineno)
                continue

            # Simple 1-byte instructions
            simple_map = {
                "NOP": OP_NOP, "HALT": OP_HALT, "EI": OP_EI, "DI": OP_DI,
                "SCF": OP_SCF, "RCF": OP_RCF, "CCF": OP_CCF,
                "RET": OP_RET, "RETI": OP_RETI, "SWI": OP_SWI,
            }
            if mnem in simple_map:
                emit_bytes([simple_map[mnem]], lineno)
                continue

            if mnem == "SWAP":
                emit_bytes([OP_SWAP_A], lineno)
                continue
            if mnem == "MUL":
                emit_bytes([OP_MUL_WA], lineno)
                continue
            if mnem == "DIV":
                emit_bytes([OP_DIV_WA_C], lineno)
                continue

            if mnem == "PUSH":
                op0 = ops[0].upper()
                if op0 == "PSW":
                    emit_bytes([OP_PUSH_PSW], lineno)
                else:
                    emit_bytes([OP_PUSH_RR + REG16_MAP[op0]], lineno)
                continue

            if mnem == "POP":
                op0 = ops[0].upper()
                if op0 == "PSW":
                    emit_bytes([OP_POP_PSW], lineno)
                else:
                    emit_bytes([OP_POP_RR + REG16_MAP[op0]], lineno)
                continue

            if mnem == "INC":
                op0 = ops[0].upper()
                if op0 in REG8_MAP:
                    emit_bytes([OP_INC_R + REG8_MAP[op0]], lineno)
                else:
                    emit_bytes([OP_INC_RR + REG16_MAP[op0]], lineno)
                continue

            if mnem == "DEC":
                op0 = ops[0].upper()
                if op0 in REG8_MAP:
                    emit_bytes([OP_DEC_R + REG8_MAP[op0]], lineno)
                else:
                    emit_bytes([OP_DEC_RR + REG16_MAP[op0]], lineno)
                continue

            if mnem == "LDW":
                dst = ops[0].upper()
                src = ops[1].upper()
                if src in REG16_MAP:
                    emit_bytes([OP_LDW_RR_RR, (REG16_MAP[dst] << 4) | REG16_MAP[src]], lineno)
                else:
                    v = _eval_expr(ops[1], symbols) if emit else 0
                    emit_bytes([OP_LDW_RR_IMM + REG16_MAP[dst], v & 0xFF, (v >> 8) & 0xFF], lineno)
                continue

            if mnem == "LD":
                dst, src = ops[0], ops[1]
                du, su = dst.upper(), src.upper()
                if du in REG8_MAP and su in REG8_MAP:
                    emit_bytes([OP_LD_R_R, (REG8_MAP[du] << 3) | REG8_MAP[su]], lineno)
                elif du in REG8_MAP and su == "(HL)":
                    emit_bytes([OP_LD_R_HL, REG8_MAP[du]], lineno)
                elif du == "(HL)" and su in REG8_MAP:
                    emit_bytes([OP_LD_HL_R, REG8_MAP[su]], lineno)
                elif du in REG8_MAP and su.startswith("(IX"):
                    disp = su[3:-1].strip() or "0"
                    d = _eval_expr(disp, symbols) if emit else 0
                    emit_bytes([OP_LD_R_IXD, REG8_MAP[du], d & 0xFF], lineno)
                elif du.startswith("(IX") and su in REG8_MAP:
                    disp = du[3:-1].strip() or "0"
                    d = _eval_expr(disp, symbols) if emit else 0
                    emit_bytes([OP_LD_IXD_R, REG8_MAP[su], d & 0xFF], lineno)
                elif du in REG8_MAP and src.startswith("(") and src.endswith(")"):
                    addr = _eval_expr(src[1:-1], symbols) if emit else 0
                    emit_bytes([OP_LD_R_MEM, REG8_MAP[du], addr & 0xFF, (addr >> 8) & 0xFF], lineno)
                elif dst.startswith("(") and dst.endswith(")") and su in REG8_MAP:
                    addr = _eval_expr(dst[1:-1], symbols) if emit else 0
                    emit_bytes([OP_LD_MEM_R, REG8_MAP[su], addr & 0xFF, (addr >> 8) & 0xFF], lineno)
                elif dst.startswith("(") and dst.endswith(")"):
                    addr = _eval_expr(dst[1:-1], symbols) if emit else 0
                    imm = _eval_expr(src, symbols) if emit else 0
                    emit_bytes([OP_LD_MEM_IMM, addr & 0xFF, (addr >> 8) & 0xFF, imm & 0xFF], lineno)
                elif du in REG8_MAP:
                    imm = _eval_expr(src, symbols) if emit else 0
                    emit_bytes([OP_LD_R_IMM + REG8_MAP[du], imm & 0xFF], lineno)
                else:
                    raise AssemblyError(f"Line {lineno}: Unsupported LD operands '{dst}, {src}'")
                continue

            alu_imm = {"ADD": OP_ADD_A_IMM, "SUB": OP_SUB_A_IMM, "AND": OP_AND_A_IMM, "OR": OP_OR_A_IMM, "XOR": OP_XOR_A_IMM, "CMP": OP_CMP_A_IMM}
            alu_reg = {"ADD": OP_ADD_A_R, "ADDC": OP_ADDC_A_R, "SUB": OP_SUB_A_R, "SUBB": OP_SUBB_A_R, "AND": OP_AND_A_R, "OR": OP_OR_A_R, "XOR": OP_XOR_A_R, "CMP": OP_CMP_A_R}
            if mnem in alu_reg:
                dst, src = ops[0], ops[1]
                if mnem == "CMP" and dst.startswith("(") and dst.endswith(")"):
                    addr = _eval_expr(dst[1:-1], symbols) if emit else 0
                    imm = _eval_expr(src, symbols) if emit else 0
                    emit_bytes([OP_CMP_MEM_IMM, addr & 0xFF, (addr >> 8) & 0xFF, imm & 0xFF], lineno)
                elif src.upper() in REG8_MAP:
                    emit_bytes([alu_reg[mnem], REG8_MAP[src.upper()]], lineno)
                else:
                    imm = _eval_expr(src, symbols) if emit else 0
                    emit_bytes([alu_imm[mnem], imm & 0xFF], lineno)
                continue

            shift_map = {"SHLC": OP_SHLC_R, "SHRC": OP_SHRC_R, "ROLC": OP_ROLC_R, "RORC": OP_RORC_R}
            if mnem in shift_map:
                emit_bytes([shift_map[mnem], REG8_MAP[ops[0].upper()]], lineno)
                continue

            bit_mem = {"SET": OP_SET_MEM, "CLR": OP_CLR_MEM, "CPL": OP_CPL_MEM, "TEST": OP_TEST_MEM}
            bit_reg = {"SET": OP_SET_R, "CLR": OP_CLR_R, "TEST": OP_TEST_R}
            if mnem in bit_mem:
                bit = _eval_expr(ops[0], symbols) & 0x07
                target = ops[1]
                if target.startswith("(") and target.endswith(")"):
                    addr = _eval_expr(target[1:-1], symbols) if emit else 0
                    emit_bytes([bit_mem[mnem], bit, addr & 0xFF, (addr >> 8) & 0xFF], lineno)
                else:
                    emit_bytes([bit_reg[mnem], bit, REG8_MAP[target.upper()]], lineno)
                continue

            if mnem == "JP":
                if len(ops) == 1:
                    addr = _eval_expr(ops[0], symbols) if emit else 0
                    emit_bytes([OP_JP, addr & 0xFF, (addr >> 8) & 0xFF], lineno)
                else:
                    cc = COND_CODES[ops[0].upper()]
                    addr = _eval_expr(ops[1], symbols) if emit else 0
                    emit_bytes([OP_JP_CC, cc, addr & 0xFF, (addr >> 8) & 0xFF], lineno)
                continue

            if mnem == "JR":
                if len(ops) == 1:
                    target = _eval_expr(ops[0], symbols) if emit else pc + 2
                    rel = (target - (pc + 2)) & 0xFF
                    emit_bytes([OP_JR, rel], lineno)
                else:
                    cc = COND_CODES[ops[0].upper()]
                    target = _eval_expr(ops[1], symbols) if emit else pc + 3
                    rel = (target - (pc + 3)) & 0xFF
                    emit_bytes([OP_JR_CC, cc, rel], lineno)
                continue

            if mnem == "CALL":
                addr = _eval_expr(ops[0], symbols) if emit else 0
                emit_bytes([OP_CALL, addr & 0xFF, (addr >> 8) & 0xFF], lineno)
                continue

            if mnem == "DJNZ":
                reg = ops[0].upper()
                op_code = OP_DJNZ_B if reg == "B" else OP_DJNZ_C
                target = _eval_expr(ops[1], symbols) if emit else pc + 2
                rel = (target - (pc + 2)) & 0xFF
                emit_bytes([op_code, rel], lineno)
                continue

            raise AssemblyError(f"Line {lineno}: Unknown instruction '{mnem}'")

        return rom, addr_to_line

    run_pass(emit=False)
    rom, addr_to_line = run_pass(emit=True)
    return bytes(rom), addr_to_line, symbols

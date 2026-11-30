; ============================================================================
; EXPERIMENTAL TEST FIRMWARE FOR TOSHIBA TMP87PM40AN (TLCS-870, 8-bit)
; ============================================================================
; DISCLAIMER:
;   This is an EXPERIMENTAL, AUTHORED TEST FIRMWARE created for academic
;   simulation and demonstration. It is NOT the original LG 6870ER9001A-0
;   OTP firmware (which is protected/inaccessible).
;
; Demonstrates:
;   1. MCU Initialization (SP, Port directions, RAM init, Interrupts)
;   2. Digital Output Activation (P0 -> ULN2004A/Relays, P3/P4 -> Display/LEDs)
;   3. Digital Input Reading (P1 -> Buttons, P2 -> Rotary Selector)
;   4. 16-bit Timer TC1 Configuration & Counting
;   5. Interrupt Handling (INTTC1 ISR -> Heartbeat LED & Tick Counter)
;   6. 8-bit ADC Acquisition (AIN0 Pressostat Water Level)
;   7. Simple Washing-Machine Control Sequence (IDLE->FILL->WASH->DRAIN->SPIN)
; ============================================================================

; RAM Variables (above 16 register banks 0x0040..0x00BF)
VAR_TICK    .EQU 0x00C0     ; Incremented by INTTC1 ISR
VAR_STATE   .EQU 0x00C1     ; 0=IDLE,1=FILL,2=WASH,3=DRAIN,4=SPIN,5=FINISH
VAR_PROG    .EQU 0x00C2     ; Selected program (from rotary P2)
VAR_LEVEL   .EQU 0x00C3     ; Last ADC reading (AIN0)
VAR_SUBSTEP .EQU 0x00C4     ; Sub-cycle counter for WASH alternation

        .ORG 0x8000

RESET_ENTRY:
        DI                      ; 1. Disable interrupts during init
        LDW SP, #0x043F         ; Set Stack Pointer to top of 1 KB RAM

        ; Configure I/O Port Directions (1=Output, 0=Input)
        LD (P0CR), #0x3F        ; P0[5:0] -> ULN2004A / Relays K1..K5 + Buzzer
        LD (P1CR), #0x00        ; P1[7:0] -> Push Buttons (Inputs)
        LD (P2CR), #0x00        ; P2[7:0] -> Rotary Selector (Inputs)
        LD (P3CR), #0xFF        ; P3[7:0] -> 7-Segment Segments (Outputs)
        LD (P4CR), #0xFF        ; P4[7:0] -> Status LEDs / Digit Enable
        LD (P6CR), #0x00        ; P6[7:0] -> AIN0..AIN7 Analog Inputs

        ; Clear Outputs & RAM state
        LD (P0DR), #0x00
        LD (P3DR), #0x3F        ; Display '0'
        LD (P4DR), #0x01        ; IDLE LED
        LD (VAR_TICK), #0x00
        LD (VAR_STATE), #0x00
        LD (VAR_PROG), #0x01
        LD (VAR_LEVEL), #0x00
        LD (VAR_SUBSTEP), #0x00

        ; 4. Configure 16-bit Timer TC1 (Compare = 0x00C8, Enable + IRQ Enable)
        LD (TREG1L), #0xC8
        LD (TREG1H), #0x00
        LD (TC1CR), #0x03       ; bit0=Enable, bit1=IRQ Enable
        LD (EIR), #0x02         ; Enable INTTC1 (bit 1)
        EI                      ; Enable Master Interrupt Flag (IMF=1)

; ----------------------------------------------------------------------------
; Main Control Loop
; ----------------------------------------------------------------------------
MAIN_LOOP:
        ; 6. Read ADC Channel 0 (AIN0 - Pressostat Level)
        LD (ADCCR), #0x08       ; Select AIN0, Start conversion
ADC_WAIT:
        TEST 4, (ADCCR)         ; Check EOC bit 4 (ZF=1 while 0)
        JR Z, ADC_WAIT
        LD A, (ADCDR)
        LD (VAR_LEVEL), A

        ; 3. Read Rotary Selector (P2)
        LD A, (P2DR)
        AND A, #0x0F
        LD (VAR_PROG), A

        ; Dispatch State Machine
        LD A, (VAR_STATE)
        CMP A, #0x00
        JR Z, ST_IDLE
        CMP A, #0x01
        JR Z, ST_FILL
        CMP A, #0x02
        JR Z, ST_WASH
        CMP A, #0x03
        JR Z, ST_DRAIN
        CMP A, #0x04
        JR Z, ST_SPIN
        JR ST_FINISH

; --- STATE 0: IDLE ---
ST_IDLE:
        LD (P0DR), #0x00        ; All relays OFF
        LD (P3DR), #0x73        ; 'P' on 7-seg
        ; Check START button (P1.0 active low)
        TEST 0, (P1DR)          ; ZF=1 if bit 0 == 0 (pressed)
        JR NZ, MAIN_LOOP
        LD (VAR_STATE), #0x01   ; Transition -> FILL
        JR MAIN_LOOP

; --- STATE 1: FILL (K1 Valve ON until AIN0 >= 0x80) ---
ST_FILL:
        LD (P0DR), #0x01        ; K1_VALVE ON
        LD (P3DR), #0x71        ; 'F' on 7-seg
        LD A, (VAR_LEVEL)
        CMP A, #0x80            ; Level >= ~2.5V?
        JR C, MAIN_LOOP         ; Keep filling if < 0x80
        LD (P0DR), #0x00        ; Valve OFF
        LD (VAR_SUBSTEP), #0x00
        LD (VAR_STATE), #0x02   ; Transition -> WASH
        JR MAIN_LOOP

; --- STATE 2: WASH (K2 CW -> Pause -> K3 CCW) ---
ST_WASH:
        LD (P3DR), #0x3E        ; 'U' (Wash) on 7-seg
        LD A, (VAR_SUBSTEP)
        INC A
        LD (VAR_SUBSTEP), A
        CMP A, #0x04
        JR C, WASH_CW
        CMP A, #0x06
        JR C, WASH_PAUSE
        CMP A, #0x0A
        JR C, WASH_CCW
        LD (P0DR), #0x00        ; Safe stop before DRAIN
        LD (VAR_STATE), #0x03
        JP MAIN_LOOP
WASH_CW:
        LD (P0DR), #0x02        ; K2_MOTOR_CW ON
        JP MAIN_LOOP
WASH_PAUSE:
        LD (P0DR), #0x00        ; Dead-time pause (never CW+CCW together)
        JP MAIN_LOOP
WASH_CCW:
        LD (P0DR), #0x04        ; K3_MOTOR_CCW ON
        JP MAIN_LOOP

; --- STATE 3: DRAIN (K4 Pump ON until AIN0 < 0x30) ---
ST_DRAIN:
        LD (P0DR), #0x08        ; K4_PUMP ON
        LD (P3DR), #0x5E        ; 'd' on 7-seg
        LD A, (VAR_LEVEL)
        CMP A, #0x30
        JR NC, DRAIN_CONT       ; Keep draining if >= 0x30
        LD (VAR_SUBSTEP), #0x00
        LD (VAR_STATE), #0x04   ; Transition -> SPIN
DRAIN_CONT:
        JP MAIN_LOOP

; --- STATE 4: SPIN (K2 CW + K4 Pump ON) ---
ST_SPIN:
        LD (P0DR), #0x0A        ; K2_MOTOR_CW + K4_PUMP
        LD (P3DR), #0x6D        ; 'S' on 7-seg
        LD A, (VAR_SUBSTEP)
        INC A
        LD (VAR_SUBSTEP), A
        CMP A, #0x05
        JR C, SPIN_CONT
        LD (P0DR), #0x00
        LD (VAR_STATE), #0x05   ; Transition -> FINISH
SPIN_CONT:
        JP MAIN_LOOP

; --- STATE 5: FINISH (Buzzer ON briefly -> IDLE) ---
ST_FINISH:
        LD (P0DR), #0x20        ; Buzzer ON
        LD (P3DR), #0x79        ; 'E' (End)
        LD (VAR_STATE), #0x00   ; Back to IDLE
        JP MAIN_LOOP

; ----------------------------------------------------------------------------
; 5. Interrupt Service Routine: INTTC1 (16-bit Timer 1 Match)
; ----------------------------------------------------------------------------
ISR_TC1:
        PUSH PSW
        PUSH WA
        LD A, (VAR_TICK)
        INC A
        LD (VAR_TICK), A
        CPL 7, (P4DR)           ; Toggle Heartbeat LED on P4.7
        POP WA
        POP PSW
        RETI

; ----------------------------------------------------------------------------
; Interrupt Vector Table (0xFFE0 - 0xFFFF)
; ----------------------------------------------------------------------------
        .ORG 0xFFF2
        .DW ISR_TC1             ; INTTC1 Vector

        .ORG 0xFFFE
        .DW RESET_ENTRY         ; Reset Vector (0xFFFE-0xFFFF)

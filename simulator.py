import sys


class Memory:
    def __init__(self, processor, size=0x10000):
        self.processor = processor
        self.data = bytearray(size)
        self.cache_block_size = 4
        self.cache_lines = 16
        self.cache_valid = [False] * self.cache_lines
        self.cache_tags = [0] * self.cache_lines
        self.cache_data = [bytearray(self.cache_block_size) for i in range(self.cache_lines)]
        self.hits = 0
        self.misses = 0

    def read_byte(self, address):
        if address == 0x80:
            return self.processor.r_int & 0xFF
        elif address == 0x81:
            return (self.processor.r_int >> 8) & 0xFF
        elif address == 0x82:
            return (self.processor.r_int >> 16) & 0xFF
        elif address == 0x83:
            return (self.processor.r_int >> 24) & 0xFF
        offer = address % self.cache_block_size
        set_idx = (address // self.cache_block_size) % self.cache_lines
        tag = (address // self.cache_block_size) // self.cache_lines
        if self.cache_valid[set_idx] and self.cache_tags[set_idx] == tag:
            self.processor.cycles += 1
            self.hits += 1
            return self.cache_data[set_idx][offer]
        self.processor.cycles += 10
        self.misses += 1
        base_addr = address - offer
        for i in range(self.cache_block_size):
            if base_addr + i < len(self.data):
                self.cache_data[set_idx][i] = self.data[base_addr + i]
        self.cache_tags[set_idx] = tag
        self.cache_valid[set_idx] = True
        return self.cache_data[set_idx][offer]

    def read_word(self, address):
        b0 = self.read_byte(address)
        b1 = self.read_byte(address + 1)
        b2 = self.read_byte(address + 2)
        b3 = self.read_byte(address + 3)
        return (b3 << 24) | (b2 << 16) | (b1 << 8) | b0

    def write_byte(self, address, value):
        self.processor.cycles += 1
        self.data[address] = value & 0xFF
        offer = address % self.cache_block_size
        set_idx = (address // self.cache_block_size) % self.cache_lines
        tag = (address // self.cache_block_size) // self.cache_lines
        if self.cache_valid[set_idx] and self.cache_tags[set_idx] == tag:
            self.cache_data[set_idx][offer] = value & 0xFF
        if 0x84 <= address <= 0x87:
            self.processor.output_buffer.append(chr(value & 0xFF))
            self.processor.log(
                f"[Такт {self.processor.cycles}] ВЫВОД: символ '{chr(value & 0xFF)}' (ASCII {value & 0xFF})"
            )

    def write_word(self, address, value):
        self.write_byte(address, value)
        self.write_byte(address + 1, value >> 8)
        self.write_byte(address + 2, value >> 16)
        self.write_byte(address + 3, value >> 24)


class Processor:
    def __init__(self, log_filename="simulator.log"):
        self.memory = Memory(self)
        self.state = "FETCH"
        self.step_cnt = 0
        self.instr_len = 0
        self.opcode = None
        self.mode = None

        self.rd = self.rs = self.rt = None
        self.op2 = 0
        self.result = 0
        self.addr = 0
        self.halted = False
        self.runtime_error = None
        self.regs = [0] * 8

        self.pc = 0x0100  # счётчик команд
        self.epc = 0x0000  # то, куда мы будем кидать pc при прерываниях
        self.sp = 0xFFFC
        self.ir = []
        self.r_int = 0  # регистр прерывания
        self.ie = 0  # разрешение прерываний

        self.cycles = 0  # cчётчик тактов
        # флаги
        self.flag_z = 0
        self.flag_n = 0
        self.flag_c = 0
        self.flag_v = 0
        self.saved_flag_z = 0
        self.saved_flag_n = 0
        self.saved_flag_c = 0
        self.saved_flag_v = 0
        # для трэпа
        self.input_schedule = []
        self.output_buffer = []
        self.in_interrupt = False

        self.log_filename = log_filename
        self.log_file = open(self.log_filename, "w", encoding="utf-8")
        self.log("Начало работы процессора")

    def tick(self):
        if self.halted:
            return False
        self.cycles += 1
        if self.check_interrupt():
            return True
        if self.state == "FETCH":
            self.fetch()
        elif self.state == "DECODE":
            self.decode()
        elif self.state == "EXECUTE":
            self.execute()
        elif self.state == "WRITEBACK":
            self.writeback()
        return not self.halted

    def fetch(self):
        if self.step_cnt == 0:
            self.opcode = self.memory.read_byte(self.pc)
            self.ir = [self.opcode]
            self.step_cnt = 1
            if self.opcode in [0x40, 0x41, 0x42, 0x43, 0x45]:
                self.instr_len = 1
            else:
                self.instr_len = 3
            return
        if len(self.ir) < self.instr_len:
            next_byte = self.memory.read_byte(self.pc + len(self.ir))
            self.ir.append(next_byte)
            if len(self.ir) == 3:
                if self.opcode in [0x30, 0x31, 0x32, 0x33, 0x34, 0x44]:
                    self.instr_len = 3  #у прыжков всегда 3 байта
                else:
                    self.mode = (self.ir[2] >> 4) & 0x0F
                    if self.mode in [0, 4, 5]:
                        self.instr_len = 3
                    elif self.mode in [2, 3, 6]:
                        self.instr_len = 5
                    elif self.mode == 1:
                        self.instr_len = 4
        if len(self.ir) == self.instr_len:
            self.log(f"[Такт {self.cycles}] FETCH завершён: IR={[f'{b:02X}' for b in self.ir]}")
            self.state = "DECODE"
            self.step_cnt = 0

    def decode(self):
        self.log(f"[Такт {self.cycles}] DECODE")
        if self.opcode not in [0x40, 0x41, 0x42, 0x43,  0x44, 0x45]:
            self.rd = (self.ir[1] >> 4) & 0x0F
            self.rs = self.ir[1] & 0x0F
            self.rt = self.ir[2] & 0x0F
        self.state = "EXECUTE"
        self.step_cnt = 0

    def execute(self):
        self.log(f"[Такт {self.cycles}] EXECUTE")
        if self.opcode == 0x00:
            if self.mode in [0, 1, 2]:
                op2 = self.get_operand_value(self.mode, self.rt)
            else:
                addr = self.get_address(self.mode, self.rs, self.rt)  # адрес
                op2 = self.memory.read_word(addr)
            self.result = self.regs[self.rs] + op2
            self.update_flags(self.result, "add", self.regs[self.rs], op2)
            self.log(
                f"[Такт {self.cycles}] EXECUTE: add R{self.rd} = "
                + "R{self.rs}({self.regs[self.rs]}) + {op2} = {self.result}"
            )

        elif self.opcode == 0x01:
            if self.mode in [0, 1, 2]:
                op2 = self.get_operand_value(self.mode, self.rt)
            else:
                addr = self.get_address(self.mode, self.rs, self.rt)  # адрес
                op2 = self.memory.read_word(addr)
            self.result = self.regs[self.rs] - op2
            self.update_flags(self.result, "sub", self.regs[self.rs], op2)
            self.log(
                f"[Такт {self.cycles}] EXECUTE: sub R{self.rd} ="
                + " R{self.rs}({self.regs[self.rs]}) - {op2} = {self.result}"
            )

        elif self.opcode == 0x02:
            if self.mode not in [0, 1, 2]:
                self.log(f"[Такт {self.cycles}] EXECUTE: adc не поддерживает MODE {self.mode}")
            op2 = self.get_operand_value(self.mode, self.rt)
            self.result = self.regs[self.rs] + op2 + self.flag_c
            self.log(
                f"[Такт {self.cycles}] EXECUTE: adc R{self.rd} ="
                + " R{self.rs}({self.regs[self.rs]}) + {op2} + C{self.flag_c} = {self.result}"
            )
            self.update_flags(self.result, "adc", self.regs[self.rs], op2, self.flag_c)

        elif self.opcode == 0x03:
            if self.mode not in [0, 1]:
                self.log(f"[Такт {self.cycles}] EXECUTE: mul поддерживает только MODE 0, 1")
            op2 = self.get_operand_value(self.mode, self.rt)
            self.result = (self.regs[self.rs] * op2) & 0xFFFFFFFF
            self.log(f"[Такт {self.cycles}] EXECUTE: mul R{self.rd} = R{self.rs} * {op2} = {self.result}")
            self.update_flags(self.result, "logic", self.regs[self.rs], op2)

        elif self.opcode == 0x04:
            if self.mode not in [0, 1]:
                self.log(f"[Такт {self.cycles}] EXECUTE: div поддерживает только MODE 0, 1")
            op2 = self.get_operand_value(self.mode, self.rt)
            if op2 == 0:
                self.log(
                    f"[Такт {self.cycles}] ОШИБКА: деление на ноль "
                    f"(div), R{self.rs}={self.regs[self.rs]}, "
                    f"операнд R{self.rt}={self.regs[self.rt]}. "
                    f"Симуляция остановлена."
                )
                self.halted = True
                return
            a = self.regs[self.rs]
            if a > 0x7FFFFFFF:
                a -= 0x100000000
            if op2 > 0x7FFFFFFF:
                op2 -= 0x100000000
            res = a // op2
            self.result = res & 0xFFFFFFFF
            self.log(f"[Такт {self.cycles}] EXECUTE: div R{self.rd} = R{self.rs} // {op2} = {self.result}")
            self.update_flags(self.result, "logic", self.regs[self.rs], op2)

        elif self.opcode == 0x05:
            if self.mode not in [0, 1]:
                self.log(f"[Такт {self.cycles}] EXECUTE: mod поддерживает только MODE 0, 1")
            op2 = self.get_operand_value(self.mode, self.rt)
            if op2 == 0:
                self.log(
                    f"[Такт {self.cycles}] ОШИБКА: деление на ноль "
                    f"(mod), R{self.rs}={self.regs[self.rs]}, "
                    f"операнд R{self.rt}={self.regs[self.rt]}. "
                    f"Симуляция остановлена."
                )
                self.halted = True
                return
            a = self.regs[self.rs]
            if a > 0x7FFFFFFF:
                a -= 0x100000000
            if op2 > 0x7FFFFFFF:
                op2 -= 0x100000000
            res = a % op2
            self.result = res & 0xFFFFFFFF
            self.log(f"[Такт {self.cycles}] EXECUTE: mod R{self.rd} = R{self.rs} // {op2} = {self.result}")
            self.update_flags(self.result, "logic", self.regs[self.rs], op2)

        elif self.opcode == 0x06:
            if self.mode in [0, 1, 2]:
                op2 = self.get_operand_value(self.mode, self.rt)
            else:
                addr = self.get_address(self.mode, self.rs, self.rt)
                op2 = self.memory.read_word(addr)
            self.result = self.regs[self.rs] & op2
            self.log(
                f"[Такт {self.cycles}] EXECUTE: and R{self.rd} ="
                + " R{self.rs}({self.regs[self.rs]}) & {op2} = {self.result}"
            )
            self.update_flags(self.result, "and", self.regs[self.rs], op2)

        elif self.opcode == 0x07:
            if self.mode in [0, 1, 2]:
                op2 = self.get_operand_value(self.mode, self.rt)
            else:
                addr = self.get_address(self.mode, self.rs, self.rt)
                op2 = self.memory.read_word(addr)
            self.result = self.regs[self.rs] | op2
            self.log(
                f"[Такт {self.cycles}] EXECUTE: or R{self.rd} = "
                + "R{self.rs}({self.regs[self.rs]}) | {op2} = {self.result}"
            )
            self.update_flags(self.result, "or", self.regs[self.rs], op2)

        elif self.opcode == 0x08:
            if self.mode != 1:
                self.log(f"[Такт {self.cycles}] EXECUTE: lsl поддерживает только MODE 1")
            op2 = self.get_operand_value(self.mode, self.rt)
            if op2 < 0:
                self.log(f"[Такт {self.cycles}] EXECUTE: lsl поддерживает только положительные сдвиги")
            self.result = (self.regs[self.rs] << op2) & 0xFFFFFFFF
            self.log(f"[Такт {self.cycles}] EXECUTE: lsl R{self.rd} = R{self.rs} << {op2} = {self.result}")
            self.update_flags(self.result, "logic", self.regs[self.rs], op2)

        elif self.opcode == 0x09:
            if self.mode != 1:
                self.log(f"[Такт {self.cycles}] EXECUTE: lsr поддерживает только MODE 1")
            op2 = self.get_operand_value(self.mode, self.rt)
            if op2 < 0:
                self.log(f"[Такт {self.cycles}] EXECUTE: lsr поддерживает только положительные сдвиги")
            self.result = (self.regs[self.rs] >> op2) & 0xFFFFFFFF
            self.log(f"[Такт {self.cycles}] EXECUTE: lsr R{self.rd} = R{self.rs} >> {op2} = {self.result}")
            self.update_flags(self.result, "logic", self.regs[self.rs], op2)

        elif self.opcode == 0x10:
            if self.mode in [0, 1, 2]:
                op2 = self.get_operand_value(self.mode, self.rt)
                self.log(f"[Такт {self.cycles}] EXECUTE: load (mov) R{self.rd} = R {self.rt}({op2})")

            else:
                addr = self.get_address(self.mode, self.rs, self.rt)
                op2 = self.memory.read_word(addr)
                self.log(f"[Такт {self.cycles}] EXECUTE: load R{self.rd} = [{addr:04X}] = {op2}")
            self.result = op2

        elif self.opcode == 0x11:
            addr = self.get_address(self.mode, self.rs, self.rt)
            value = self.regs[self.rd]
            self.memory.write_word(addr, value)
            self.log(f"[Такт {self.cycles}] EXECUTE: store R{self.rd} {addr}")

        elif self.opcode == 0x12:
            addr = self.get_address(self.mode, self.rs, self.rt)
            op2 = self.memory.read_byte(addr)
            self.log(f"[Такт {self.cycles}] EXECUTE: load_byte R{self.rd} {op2}")
            self.result = op2

        elif self.opcode == 0x13:
            addr = self.get_address(self.mode, self.rs, self.rt)
            value = self.regs[self.rd]
            self.memory.write_byte(addr, value)
            self.log(f"[Такт {self.cycles}] EXECUTE: store_byte R{self.rd} {addr}")

        elif self.opcode == 0x20:
            if self.mode in [0, 1, 2]:
                op2 = self.get_operand_value(self.mode, self.rt)
            else:
                addr = self.get_address(self.mode, self.rs, self.rt)
                op2 = self.memory.read_word(addr)
            a = self.regs[self.rs]
            self.result = a - op2
            self.log(f"[Такт {self.cycles}] EXECUTE: CMP R{self.rs}({a}) - {op2} = {self.result}")
            self.update_flags(self.result, "cmp", a, op2)

        elif self.opcode in [0x30, 0x31, 0x32, 0x33, 0x34]:
            addr = self.ir[1] | (self.ir[2] << 8)
            jump = False
            if self.opcode == 0x30:
                jump = True
            if self.opcode == 0x31:
                jump = self.flag_z == 1
            elif self.opcode == 0x32:  # jne если Z==0
                jump = self.flag_z == 0
            elif self.opcode == 0x33:  # jlt если N != V
                jump = self.flag_n != self.flag_v
            elif self.opcode == 0x34:  # jgt если Z==0 и N == V
                jump = (self.flag_z == 0) and (self.flag_n == self.flag_v)
            if jump:
                self.log(f"[Такт {self.cycles}] EXECUTE: jump to 0x{addr:04X}")
                self.pc = addr
            else:
                self.log(f"[Такт {self.cycles}] EXECUTE: no jump, continue to 0x{self.pc + self.instr_len:04X}")
                self.pc += self.instr_len

        elif self.opcode == 0x40:
            self.ie = 1
            self.log(f"[Такт {self.cycles}] EXECUTE: int_enable (прерывания разрешены)")

        elif self.opcode == 0x41:
            self.ie = 0
            self.log(f"[Такт {self.cycles}] EXECUTE: int_disable (прерывания запрещены)")

        elif self.opcode == 0x42:
            self.log(f"[Такт {self.cycles}] EXECUTE: reti (возврат на 0x{self.epc:04X})")
            self.pc = self.epc
            self.flag_z = self.saved_flag_z
            self.flag_n = self.saved_flag_n
            self.flag_c = self.saved_flag_c
            self.flag_v = self.saved_flag_v
            self.ie = 1
            self.in_interrupt = False

        elif self.opcode == 0x43:
            self.log(f"[Такт {self.cycles}] EXECUTE: halt - остановка процессора")
            self.halted = True
            self.state = "HALT"
            return
        elif self.opcode == 0x44:
            addr = self.ir[1] | (self.ir[2] << 8)
            return_address = self.pc + self.instr_len

            self.memory.write_word(self.sp, return_address)
            self.sp -= 4
            self.pc = addr

            self.log(
                f"[Такт {self.cycles}] EXECUTE: call 0x{addr:04X}, "
                f"возврат на 0x{return_address:04X}"
            )

        elif self.opcode == 0x45:
            self.sp += 4
            return_address = self.memory.read_word(self.sp)
            self.pc = return_address

            self.log(
                f"[Такт {self.cycles}] EXECUTE: ret, "
                f"возврат на 0x{return_address:04X}"
            )
        else:
            self.log(f"Неизвестная команда 0x{self.opcode:02X}")

        self.state = "WRITEBACK"
        self.step_cnt = 0

    def writeback(self):
        self.log(f"[Такт {self.cycles}] WRITEBACK")
        if self.opcode in [0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x10, 0x12]:
            self.write_register(self.rd, self.result)

        if self.opcode in [0x30, 0x31, 0x32, 0x33, 0x34, 0x44, 0x45]:
            pass
        elif self.opcode == 0x42:
            pass
        else:
            self.pc += self.instr_len

        self.dump_state()
        self.state = "FETCH"
        self.step_cnt = 0

    def run(self):
        self.log("Процессор запущен")
        limit = 100000

        try:
            while self.tick():
                if self.cycles > limit:
                    self.log(f"Лимит {limit} тактов превышен")
                    break

        except Exception as e:
            self.runtime_error = f"{type(e).__name__}: {e}"
            self.halted = True
            self.log(f"[Такт {self.cycles}] ОШИБКА ВЫПОЛНЕНИЯ: {self.runtime_error}")
            self.log("Симуляция аварийно остановлена.")

        finally:
            self.log(f"Stop. Всего тактов: {self.cycles}")
            self.close()

    def write_register(self, rd, result):
        if rd == 15:
            self.log(f"[Такт {self.cycles}] WRITEBACK: попытка записи в R_INT запрещена")
        elif rd < 8:
            result_32 = result & 0xFFFFFFFF
            self.regs[rd] = result_32
            self.log(f"[Такт {self.cycles}] WRITEBACK: R{rd} = {result_32:08X}")
        else:
            self.log(f"[Такт {self.cycles}] WRITEBACK: регистр {rd} зарезервирован")

    def update_flags(self, result, operation=None, a=None, b=None, carry=0):
        result_32 = result & 0xFFFFFFFF
        self.flag_n = (result_32 >> 31) & 1
        if result_32 == 0:
            self.flag_z = 1
        else:
            self.flag_z = 0
        if a is not None and b is not None:
            a_32 = a & 0xFFFFFFFF
            b_32 = b & 0xFFFFFFFF
            sign_a = (a_32 >> 31) & 1
            sign_b = (b_32 >> 31) & 1
            sign_r = (result_32 >> 31) & 1
            if operation in ["sub", "cmp"]:
                if a_32 < b_32:
                    self.flag_c = 1
                else:
                    self.flag_c = 0
                if (sign_a != sign_b) and (sign_r != sign_a):
                    self.flag_v = 1
                else:
                    self.flag_v = 0
            elif operation in ["add", "adc"]:
                if (a_32 + b_32 + carry) > 0xFFFFFFFF:
                    self.flag_c = 1
                else:
                    self.flag_c = 0
                if (sign_a == sign_b) and (sign_r != sign_a):
                    self.flag_v = 1
                else:
                    self.flag_v = 0
            elif operation in ["and", "or"] or operation == "logic":
                self.flag_c = 0
                self.flag_v = 0

    def check_interrupt(self):
        if self.in_interrupt:
            while self.input_schedule and self.cycles >= self.input_schedule[0][0]:
                tick, value = self.input_schedule.pop(0)
                self.log(f"[Такт {self.cycles}] Прерывание в прерывании (событие на такте {tick} отброшено)")
            return False
        if self.state != "FETCH" or self.step_cnt != 0 or self.ie != 1:
            return False
        if self.ie == 1 and len(self.input_schedule) > 0:
            if self.cycles >= self.input_schedule[0][0]:
                tick, value = self.input_schedule.pop(0)
                self.log(f"[Такт {self.cycles}] - прерывание (trap)")
                self.log(f"Сохраняем PC=0x{self.pc:04X} в EPC")
                self.log(f"Записываем значение {value} в R_INT")
                self.epc = self.pc
                self.epc = self.pc
                self.saved_flag_z = self.flag_z
                self.saved_flag_n = self.flag_n
                self.saved_flag_c = self.flag_c
                self.saved_flag_v = self.flag_v
                self.r_int = value
                self.ie = 0
                self.pc = 0x0
                self.in_interrupt = True
                return True
        return False

    def get_operand_value(self, mode, rt):
        if mode == 0:
            if rt == 15:
                return self.r_int
            return self.regs[rt]

        elif mode == 1:
            imm = self.ir[3]
            if imm >= 0x80:
                imm = imm - 0x100
            return imm

        elif mode == 2:
            imm = (self.ir[4] << 8) | self.ir[3]
            if imm >= 0x8000:
                imm = imm - 0x10000
            return imm

        else:
            return 0

    def get_address(self, mode, rs, rt):
        if mode == 3:  # прямой адрес
            return (self.ir[4] << 8) | self.ir[3]
        elif mode == 4:  # косвенный
            return self.regs[rs]
        elif mode == 5:  # +индекс [Rs + Rt]
            return self.regs[rs] + self.regs[rt]
        elif mode == 6:  # константа+индекс [addr16 + Rt]
            return ((self.ir[4] << 8) | self.ir[3]) + self.regs[rt]
        else:
            raise ValueError(f"Недопустимый режим адресации: {mode}, PC=0x{self.pc:04X}, IR={self.ir}")

    def log(self, message):
        self.log_file.write(message + "\n")

    def dump_state(self):
        regs_str = ", ".join([f"R{i}={self.regs[i]:08X}" for i in range(8)])
        flags_str = f"z={self.flag_z} n={self.flag_n} c={self.flag_c} v={self.flag_v}"
        ie_str = f"IE={self.ie}"
        self.log(f"[state] {regs_str} | flags: {flags_str} | {ie_str}")

    def close(self):
        self.log("~" * 60)
        self.log("The end.")
        self.log("~" * 60)
        self.log_file.close()

    def load_program(self, filename, base_addr=0x0000):
        with open(filename, "rb") as f:
            program_bytes = f.read()
        end_addr = base_addr + len(program_bytes)
        if end_addr > len(self.memory.data):
            raise ValueError(f"Ошибка: программа {len(program_bytes)} байт не помещается в память...")
        self.memory.data[base_addr:end_addr] = program_bytes
        self.log(f"Загружена программа из {filename}")

    def load_schedule(self, input_file):
        schedule = []
        with open(input_file) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) == 2:
                    tick = int(parts[0])
                    value = int(parts[1])
                    schedule.append((tick, value))
        return schedule


if __name__ == "__main__":
    if len(sys.argv) > 1:
        bin_file = sys.argv[1]
    else:
        bin_file = "program.bin"
    cpu = Processor(log_filename="simulator.log")
    try:
        cpu.load_program(bin_file, base_addr=0x0000)
    except FileNotFoundError:
        print(f"Ошибка: файл {bin_file} не найден. Сначала запусти транслятор и ассемблер!")
        sys.exit(1)
    except ValueError as e:
        print(f"Ошибка: {e}")
        sys.exit(1)

    if len(sys.argv) > 2:
        schedule_file = sys.argv[2]
        cpu.input_schedule = cpu.load_schedule(schedule_file)
    else:
        cpu.input_schedule = []
    print("Выполнение программы...")
    cpu.run()
    print("\n" + "=" * 60)
    print("РЕЗУЛЬТАТЫ:")
    print(f"Всего тактов: {cpu.cycles}")
    print(f"Кэш: HIT={cpu.memory.hits}, MISS={cpu.memory.misses}")
    if cpu.output_buffer:
        print(f"Вывод программы: '{''.join(cpu.output_buffer)}'")
    else:
        print("Вывод программы: (пусто)")
    codes = [ord(c) for c in cpu.output_buffer]
    print(f"Вывод (коды байтов): {codes}")
    print("=" * 60)
    print("Подробный журнал сохранен в simulator.log")

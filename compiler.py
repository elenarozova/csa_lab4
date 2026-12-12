import sys
import re

from ast_parser import (
    Assign,
    Break,
    IfStmt,
    Interrupt,
    LetDecl,
    PrintByte,
    PrintWord,
    Program,
    String,
    WhileStmt,
    parse_a_lot_of_conditions,
    parse_expression,
    print_ast,
    FunctionDecl,
    FunctionCall,
    Return,
)

symbol_table = {"count": 0x3000}
var_addr = 0x3004
data_addr = 0x3008
data_lines: list[str] = []
string_addresses: dict[str, int] = {}
function_param_addrs: dict[str, list[int]] = {}
function_param_names: dict[str, list[str]] = {}
function_local_symbols: dict[str, dict[str, int]] = {}
global_symbol_table: dict[str, int] = {"count": 0x3000}
if_counter = 0
while_counter = 0
block: list[str] = []
current_if_label = ""
current_if_stmt = None
flag_for_if = 0
in_interrupt = False
output_lines: list[str] = []
program_ast = Program()
context_stack = [program_ast]
in_function = False
current_function = ""
function_output: list[str] = []
function_names: set[str] = set()


def add_to_current_context(node):
    context_stack[-1].add(node)


def printl(line):
    if in_function:
        function_output.append(line)
    else:
        output_lines.append(line)

def allocate_word_slot():
    global var_addr
    address = (var_addr + 3) & ~3
    if address + 4 > 0x4000:
        raise ValueError(
            "Переполнена область статических данных (0x3000–0x3FFF)"
        )
    var_addr = address + 4
    return address


def split_arguments(text):
    if not text.strip():
        return []

    result = []
    start = 0
    depth = 0
    in_string = False

    for index, char in enumerate(text):
        if char == '"':
            in_string = not in_string
        elif not in_string:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif char == "," and depth == 0:
                result.append(text[start:index].strip())
                start = index + 1

    result.append(text[start:].strip())

    if any(not item for item in result):
        raise ValueError("Пустой аргумент при вызове функции")

    return result


def parse_function_call(value):
    match = re.fullmatch(
        r"([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)",
        value.strip()
    )

    if not match:
        return None

    return match.group(1), split_arguments(match.group(2))


def emit_function_call(name, args):
    if name not in function_param_addrs:
        raise ValueError(f"Неизвестная функция: {name}")

    expected = function_param_addrs[name]

    if len(args) != len(expected):
        raise ValueError(
            f"Функция {name} ожидает {len(expected)} аргументов, "
            f"получено {len(args)}"
        )

    for expression, address in zip(args, expected):
        if expression.startswith('"') and expression.endswith('"'):
            raise ValueError(
                "Передача строковых литералов в параметры пока не поддерживается"
            )

        if parse_function_call(expression):
            raise ValueError(
                "Вложенные вызовы функций в аргументах пока не поддерживаются"
            )

        if do_if_math(expression, "r0") == 0:
            load_operand(expression, "r0")

        printl(f"store [0x{address:04X}], r0")

    printl(f"call {name}")

def translate(input_file, output_file):
    global flag_for_if, in_interrupt, function_names, in_function, function_local_symbols
    global symbol_table, var_addr, data_addr, data_lines, output_lines
    global function_output, function_param_addrs, function_param_names
    global string_addresses
    global program_ast, context_stack, block, if_counter, while_counter
    global global_symbol_table, current_function

    symbol_table = {"count": 0x3000}
    global_symbol_table = {"count": 0x3000}
    var_addr = 0x3004
    data_lines = []
    string_addresses = {}
    function_local_symbols = {}
    output_lines = []
    function_output = []
    function_param_addrs = {}
    function_param_names = {}
    program_ast = Program()
    context_stack = [program_ast]
    block = []
    if_counter = 0
    while_counter = 0
    flag_for_if = 0
    in_interrupt = False
    in_function = False
    current_function = ""

    with open(input_file, encoding="utf-8") as f:
        source_lines = f.readlines()

    current_pre_function = None
    function_brace_depth = 0

    for source_line in source_lines:
        stripped = source_line.strip()

        function_match = re.match(
            r"function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\((.*?)\)\s*\{",
            stripped
        )

        if function_match:
            current_pre_function = function_match.group(1)
            function_local_symbols[current_pre_function] = {}
            function_brace_depth = (
                stripped.count("{") - stripped.count("}")
            )
            continue

        let_match = re.match(
            r'let\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$',
            stripped
        )

        if let_match:
            name, value = let_match.groups()

            if current_pre_function is None:
                target_symbols = global_symbol_table
            else:
                target_symbols = function_local_symbols[
                    current_pre_function
                ]

            if name not in target_symbols:
                if value.startswith('"') and value.endswith('"'):
                    text = value[1:-1]
                    encoded = [ord(char) for char in text]

                    if any(byte > 255 for byte in encoded):
                        raise ValueError(
                            "pstr поддерживает только символы "
                            "размером в один байт"
                        )

                    if name in string_addresses:
                        raise ValueError(
                            f"Повторное имя строковой переменной: {name}"
                        )

                    current_addr = var_addr
                    string_addresses[name] = current_addr
                    target_symbols[name] = current_addr
                    var_addr += len(encoded) + 1

                else:
                    current_addr = allocate_word_slot()
                    target_symbols[name] = current_addr

        if current_pre_function is not None:
            function_brace_depth += (
                stripped.count("{") - stripped.count("}")
            )

            if function_brace_depth == 0:
                current_pre_function = None

    symbol_table.update(global_symbol_table)
    for source_line in source_lines:
        match = re.match(
            r"\s*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\((.*?)\)\s*\{",
            source_line
        )

        if match:
            name = match.group(1)
            params = split_arguments(match.group(2))

            if name in function_param_addrs:
                raise ValueError(f"Повторное объявление функции: {name}")

            if len(set(params)) != len(params) or any(
                not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", item)
                for item in params
            ):
                raise ValueError(
                    f"Некорректный список параметров функции {name}"
                )

            addresses = []

            for _ in params:
                addresses.append(allocate_word_slot())

            function_param_addrs[name] = addresses
            function_param_names[name] = params

    function_names = set(function_param_addrs)
    with open(input_file) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            function_match = re.match(
                r"function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\((.*?)\)\s*\{",
                line
            )

            if function_match:
                if in_function or block:
                    raise ValueError(
                        "Объявление функции допустимо только на верхнем уровне"
                    )

                in_function = True
                current_function = function_match.group(1)
                params = function_param_names[current_function]

                scoped_symbols = dict(global_symbol_table)
                scoped_symbols.update(
                    function_local_symbols.get(current_function, {})
                )

                for param_name, param_addr in zip(
                    params,
                    function_param_addrs[current_function]
                ):
                    if param_name in scoped_symbols:
                        raise ValueError(
                            f"Параметр {param_name} функции "
                            f"{current_function} конфликтует с глобальной переменной"
                        )

                    scoped_symbols[param_name] = param_addr

                symbol_table = scoped_symbols

                function_body = Program()
                context_stack.append(function_body)

                program_ast.add(FunctionDecl(current_function, params, function_body))
                printl(f"{current_function}:")
                continue

            if line.startswith("interrupt"):
                in_interrupt = True
                printl("org 0x00")
                printl("store [0x0088], r0")
                printl("store [0x008C], r1")
                printl("store [0x0090], r2")
                printl("store [0x0094], r3")
                interrupt_body = Program()
                context_stack.append(interrupt_body)
                continue

            elif line == "}" and in_interrupt:
                in_interrupt = False
                printl("load r0, [0x0088]")
                printl("load r1, [0x008C]")
                printl("load r2, [0x0090]")
                printl("load r3, [0x0094]")
                printl("reti")
                printl("org 0x100")
                printl("int_enable")
                int_body = context_stack.pop()
                int_node = Interrupt(int_body)
                program_ast.statements.insert(0, int_node)
                continue
            if in_function and line == "}" and not block:
                context_stack.pop()
                symbol_table = dict(global_symbol_table)

                in_function = False
                current_function = ""
                continue

            if line.startswith("}"):
                if flag_for_if != 0:
                    do_decide(line)
                end_op()
                line = line.replace("}", "").strip()
                if not line:
                    continue
            if flag_for_if != 0:
                do_decide(line)

            if line.startswith("let"):
                do_let(line)
            elif line.startswith("while"):
                do_while(line)
            elif line.startswith("if"):
                do_if(line)
            elif line.startswith("break"):
                do_break()
            elif line.startswith("print_word") or line.startswith("print_byte"):
                do_print(line)
            elif "=" in line:
                do_change_value(line)
            if line.startswith("return "):
                if not in_function:
                    raise ValueError("return разрешён только внутри function")
                do_return(line)
                continue

    if flag_for_if != 0:
        printl(f"{flag_for_if}:")
    printl("halt")
    output_lines.extend(function_output)
    output_lines.extend(data_lines)
    with open("program_ast.txt", "w") as f:
        print_ast(program_ast, file=f)
    with open(output_file, "w") as f:
        f.write("\n".join(output_lines))

def do_return(line):
    value_part = line[len("return "):].strip()
    return_node = Return(parse_expression(value_part, symbol_table))
    add_to_current_context(return_node)

    if do_if_math(value_part, "r0") == 0:
        load_operand(value_part, "r0")

    printl("ret")



def do_let(line):
    global var_addr, symbol_table, global_symbol_table

    parts = line.split("=", 1)
    var_part = parts[0].strip()
    value_part = parts[1].strip()
    var_name = var_part.replace("let ", "").strip()
    if value_part.startswith('"') and value_part.endswith('"'):
        text = value_part[1:-1]
        if var_name not in string_addresses:
            raise ValueError(
                f"Строка {var_name} не была учтена при предварительном анализе"
            )
        current_addr = string_addresses[var_name]
        symbol_table[var_name] = current_addr
        if not in_function:
            global_symbol_table[var_name] = current_addr

        add_to_current_context(
            LetDecl(var_name, String(text))
        )

        put_pstr(text, current_addr)
        return

    if var_name in symbol_table:
        current_addr = symbol_table[var_name]
    else:
        current_addr = allocate_word_slot()
        symbol_table[var_name] = current_addr

        if not in_function:
            global_symbol_table[var_name] = current_addr

    #Вызов функции
    call = parse_function_call(value_part)

    if call and call[0] in function_names:
        function_name, args = call

        let_node = LetDecl(
            var_name,
            FunctionCall(
                function_name,
                [
                    parse_expression(arg, symbol_table)
                    for arg in args
                ]
            )
        )

        add_to_current_context(let_node)
        emit_function_call(function_name, args)

        printl(
            f"store [0x{symbol_table[var_name]:04X}], r0"
        )
        return
    value_node = parse_expression(value_part, symbol_table)
    let_node = LetDecl(var_name, value_node)
    add_to_current_context(let_node)

    if do_if_math(value_part, "r0") == 0:
        load_operand(value_part, "r0")
    printl(f"store [0x{symbol_table[var_name]:04X}], r0")

def put_pstr(text, current_addr):
    encoded = [ord(char) for char in text]

    if any(value > 255 for value in encoded):
        raise ValueError(
            "pstr поддерживает только символы размером в один байт"
        )

    printl(f"load r0, #{len(encoded)}")
    printl(f"store_byte [0x{current_addr:04X}], r0")

    for offset, value in enumerate(encoded, start=1):
        printl(f"load r0, #{value}")
        printl(
            f"store_byte [0x{current_addr + offset:04X}], r0"
        )

    return current_addr + len(encoded) + 1

def load_operand(value, register):
    if ("read_word" in value) or ("read_byte" in value):
        if in_interrupt:
            printl(f"load {register}, [0x80]")
            return
        value_m = value.split("(")
        addr = value_m[1].strip().replace(")", "")
        if do_if_math(addr, "r1") == 0:
            load_operand(addr, "r1")
        if "read_byte" in value:
            printl(f"load_byte {register}, [r1]")
        else:
            printl(f"load {register}, [r1]")

    elif value.lstrip("-").isdigit() or value.startswith("0x"):
        printl(f"load {register}, #{value}")

    elif value in string_addresses:
        # Имя строки обозначает адрес Pascal-строки.
        printl(
            f"load {register}, #0x{string_addresses[value]:04X}"
        )

    else:
        printl(
            f"load {register}, [0x{symbol_table[value]:04X}]"
        )


def do_if_math(line, reg="r0"):
    oper = None
    str_oper = None
    if line.startswith("-"):
        return 0
    if line.startswith("adc("):
        args = line[4:-1].split(",")
        if len(args) != 2:
            print("Ошибка: adc требует 2 аргумента: adc(Rs, Op2)")
            sys.exit(1)
        rs_arg = args[0].strip()
        op2_arg = args[1].strip()
        if do_if_math(rs_arg, reg) == 0:
            load_operand(rs_arg, reg)
        if in_interrupt:
            temp_reg = "r2" if reg != "r2" else "r3"
        else:
            temp_reg = "r5" if reg == "r4" else "r4"
        if do_if_math(op2_arg, temp_reg) == 0:
            load_operand(op2_arg, temp_reg)
        printl(f"adc {reg}, {reg}, {temp_reg}")
        return 1
    if "read_byte(" in line or "read_word(" in line:
        return 0
    if ">>" in line:
        parts = line.split(">>")
        if len(parts) != 2:
            print(f"Ошибка: некорректный оператор >> в выражении '{line}'")
            sys.exit(1)
        sec_oper = parts[1].strip()
        if sec_oper.startswith("-"):
            print(f"Ошибка: сдвиг на отрицательное число запрещён ('{line}')")
            sys.exit(1)
        if not (sec_oper.isdigit() or sec_oper.startswith("0x")):
            print(f"Ошибка: сдвигать можно только на константу ('{line}')")
            sys.exit(1)
        oper = ">>"
        str_oper = "lsr"

    elif "<<" in line:
        parts = line.split("<<")
        if len(parts) != 2:
            print(f"Ошибка: некорректный оператор << в выражении '{line}'")
            sys.exit(1)
        sec_oper = parts[1].strip()
        if sec_oper.startswith("-"):
            print(f"Ошибка: сдвиг на отрицательное число запрещён ('{line}')")
            sys.exit(1)
        if not (sec_oper.isdigit() or sec_oper.startswith("0x")):
            print(f"Ошибка: сдвигать можно только на константу ('{line}')")
            sys.exit(1)
        oper = "<<"
        str_oper = "lsl"

    if "&" in line:
        oper = "&"
        str_oper = "and"
    elif "|" in line:
        oper = "|"
        str_oper = "or"
    elif "+" in line:
        oper = "+"
        str_oper = "add"
    elif "-" in line:
        oper = "-"
        str_oper = "sub"
    elif "/" in line:
        oper = "/"
        str_oper = "div"
    elif "*" in line:
        oper = "*"
        str_oper = "mul"
    elif "%" in line:
        oper = "%"
        str_oper = "mod"
    elif "=" in line:
        return 0
    if oper is None:
        return 0
    operands = line.strip().split(oper)
    left = operands[0].strip()
    right = operands[1].strip()

    if do_if_math(left, reg) == 0:
        load_operand(left, reg)
    if oper != ">>" and oper != "<<":
        if in_interrupt:
            temp_reg = "r2" if reg != "r2" else "r3"
        else:
            temp_reg = "r5" if reg == "r4" else "r4"
        if do_if_math(right, temp_reg) == 0:
            load_operand(right, temp_reg)
        printl(f"{str_oper} {reg}, {reg}, {temp_reg}")
    else:
        printl(f"{str_oper} {reg}, {reg}, #{right}")
    return 1


def do_if(line):
    global if_counter, flag_for_if

    condition = line.split("(")[1].split(")")[0].strip()
    condition_ast = parse_a_lot_of_conditions(condition, symbol_table)
    if_body = Program()
    if_stmt = IfStmt(condition_ast, None)
    add_to_current_context(if_stmt)
    context_stack.append(if_body)
    check_condition(condition, f"else_{if_counter}")

    block.append(["if", if_counter, if_stmt])
    if_counter += 1


def do_else():
    global flag_for_if
    else_body = Program()
    context_stack.append(else_body)
    num = flag_for_if.split("_")[2]
    block.append(["else", num, current_if_stmt])
    printl(f"jmp {flag_for_if}")
    printl(f"else_{num}:")
    flag_for_if = 0


def do_while(line):
    global while_counter
    condition = line.split("(")[1].split(")")[0].strip()
    condition_ast = parse_a_lot_of_conditions(condition, symbol_table)
    while_body = Program()

    while_stmt = WhileStmt(condition_ast, None)
    add_to_current_context(while_stmt)
    context_stack.append(while_body)
    printl(f"while_{while_counter}:")
    check_condition(condition, f"end_while_{while_counter}")
    block.append(["while", while_counter, while_stmt])
    while_counter += 1


def do_break():
    add_to_current_context(Break())
    for i in range(len(block) - 1, -1, -1):
        if block[i][0] == "while":
            printl(f"jmp end_while_{block[i][1]}")
            return


def do_print(line):
    args_str = line.split("(")[1].split(")")[0]
    args = args_str.split(",")
    value = args[0].strip()
    port = args[1].strip()
    if do_if_math(value, "r0") == 0:
        load_operand(value, "r0")
    value_node = parse_expression(value, symbol_table)
    port_node = parse_expression(port, symbol_table)
    if "print_byte" in line:
        add_to_current_context(PrintByte(value_node, port_node))
    else:
        add_to_current_context(PrintWord(value_node, port_node))

    if "+" in port:
        parts = port.split("+")
        base = parts[0].strip()
        var_name = parts[1].strip()
        var_addr = symbol_table[var_name]
        if in_interrupt:
            a, b = "r2", "r3"
        else:
            a, b = "r6", "r7"
        printl(f"load {a}, #{base}")
        printl(f"load {b}, [0x{var_addr:04X}]")
        printl(f"add {a}, {a}, {b}")
        if "print_byte" in line:
            printl(f"store_byte [{a}], r0")
        else:
            printl(f"store [{a}], r0")
    else:
        if port.startswith("0x") or port.isdigit():
            if "print_byte" in line:
                printl(f"store_byte [{port}], r0")
            else:
                printl(f"store [{port}], r0")
        else:
            printl(f"load r1, [0x{symbol_table[port]:04X}]")
            if "print_byte" in line:
                printl("store_byte [r1], r0")
            else:
                printl("store [r1], r0")


def do_change_value(line):
    parts = line.split("=")
    var_name = parts[0].strip()
    value_part = parts[1].strip()
    addr = symbol_table[var_name]

    call = parse_function_call(value_part)
    if call and call[0] in function_names:
        function_name, args = call
        assign_node = Assign(
            var_name,
            FunctionCall(
                function_name,
                [
                    parse_expression(arg, symbol_table)
                    for arg in args
                ]
            )
        )
        add_to_current_context(assign_node)
        emit_function_call(function_name, args)

        printl(f"store [0x{addr:04X}], r0")
        return
    
    value_node = parse_expression(value_part, symbol_table)
    assign_node = Assign(var_name, value_node)
    add_to_current_context(assign_node)

    if value_part == var_name:
        return

    if do_if_math(value_part, "r0") == 0:
        load_operand(value_part, "r0")
    printl(f"store [0x{addr:04X}], r0")


def do_decide(line):
    global flag_for_if
    if line.startswith("else"):
        do_else()
    else:
        num = flag_for_if.split("_")[2]
        printl(f"else_{num}:")
        printl(f"{flag_for_if}:")
    flag_for_if = 0


def end_op():
    global flag_for_if, current_if_stmt
    if not block:
        return
    end_block = block.pop()
    end_block_type = end_block[0]
    end_block_number = end_block[1]

    if end_block_type == "if":
        if_stmt = end_block[2]
        if_body = context_stack.pop()
        if_stmt.body = if_body
        current_if_stmt = if_stmt
        flag_for_if = f"end_if_{end_block_number}"
    elif end_block_type == "else":
        if_stmt = end_block[2]
        else_body = context_stack.pop()
        if_stmt.else_body = else_body
        printl(f"end_if_{end_block_number}:")
    elif end_block_type == "while":
        while_stmt = end_block[2]
        while_body = context_stack.pop()
        while_stmt.body = while_body
        printl(f"jmp while_{end_block_number}")
        printl(f"end_while_{end_block_number}:")


def check_condition(condition, label):
    if (" and " in condition) and (" or " in condition):
        print("Ошибка: нельзя смешивать 'and' и 'or' в одном условии. Используйте вложенные if.")
        sys.exit(1)
    if " and " in condition:
        operands = condition.split(" and ")
        for i in operands:
            oper = i.strip()
            do_condition(oper, label, jump_if_false=True)
    elif " or " in condition:
        body_label = label.replace("else_", "body_")
        operands = condition.split(" or ")
        for part in operands:
            do_condition(part.strip(), body_label, jump_if_false=False)
        printl(f"jmp {label}")
        printl(f"{body_label}:")
    else:
        do_condition(condition, label, jump_if_false=True)


def do_condition(condition, label, jump_if_false=True):
    if "<<" in condition or ">>" in condition:
        print("Ошибка: побитовые сдвиги (<<, >>) не поддерживаются в условиях. Разбейте выражение на несколько let.")
        sys.exit(1)

    if "<" in condition:
        oper = "<"
        str_oper1 = "jgt"
        str_oper2 = "jeq"
        if "=" in condition:
            oper = "<="
            str_oper1 = "jgt"
            str_oper2 = 0
    elif ">" in condition:
        oper = ">"
        str_oper1 = "jlt"
        str_oper2 = "jeq"
        if "=" in condition:
            oper = ">="
            str_oper1 = "jlt"
            str_oper2 = 0
    elif "==" in condition:
        oper = "=="
        str_oper1 = "jne"
        str_oper2 = 0
    elif "!=" in condition:
        oper = "!="
        str_oper1 = "jeq"
        str_oper2 = 0

    conditions = condition.split(oper)
    left = conditions[0].strip()
    right = conditions[1].strip()
    if do_if_math(left, "r0") == 0:
        load_operand(left, "r0")
    if do_if_math(right, "r5") == 0:
        load_operand(right, "r5")
    printl("cmp r0, r5")

    if jump_if_false:
        printl(f"{str_oper1} {label}")
        if str_oper2 != 0:
            printl(f"{str_oper2} {label}")
    else:
        if oper == "<":
            printl(f"jlt {label}")
        elif oper == "<=":
            printl(f"jlt {label}")
            printl(f"jeq {label}")
        elif oper == ">":
            printl(f"jgt {label}")
        elif oper == ">=":
            printl(f"jgt {label}")
            printl(f"jeq {label}")
        elif oper == "==":
            printl(f"jeq {label}")
        elif oper == "!=":
            printl(f"jne {label}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        input_file = sys.argv[1]
    else:
        input_file = "program.kot"
    translate(input_file, "program.asm")

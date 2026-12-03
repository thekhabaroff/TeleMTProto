#!/usr/bin/env python3
"""Fail-closed checks for incoming UFW port rules."""
from __future__ import annotations

import re
import shlex
import subprocess
import sys
from pathlib import Path

ACTIONS = {"ALLOW", "DENY", "REJECT", "LIMIT"}
PORT_ITEM = re.compile(r"^(\d+)(?::(\d+))?(?:/(tcp|udp))?$", re.IGNORECASE)


class PolicyError(RuntimeError):
    pass


def command(*args: str) -> str:
    result = subprocess.run(args, text=True, capture_output=True, check=False)
    if result.returncode:
        raise PolicyError(result.stderr.strip() or f"Команда завершилась с кодом {result.returncode}: {' '.join(args)}")
    return result.stdout


def ufw_state() -> tuple[str, str]:
    status = command("ufw", "status", "verbose")
    if not re.search(r"(?m)^Status:\s+active\s*$", status):
        raise PolicyError("UFW должен быть включён.")
    match = re.search(r"(?im)^Default:\s*(.*?)\s*\(incoming\),", status)
    if not match or not re.match(r"deny\b", match.group(1).strip(), re.IGNORECASE):
        raise PolicyError("Политика UFW по умолчанию должна запрещать входящие соединения.")
    rules = command("ufw", "status", "numbered")
    return status, rules


def resolve_profile(name: str) -> list[str]:
    try:
        text = command("ufw", "app", "info", name)
    except PolicyError as exc:
        raise PolicyError(f"Не удалось проверить UFW-профиль «{name}»: {exc}") from exc
    ports: list[str] = []
    in_ports = False
    for line in text.splitlines():
        stripped = line.strip()
        if re.match(r"(?i)^ports\s*:", stripped):
            in_ports = True
            ports.extend(re.findall(r"\d+(?::\d+)?(?:/(?:tcp|udp))?", stripped.split(":", 1)[1], re.I))
            continue
        if in_ports:
            if not stripped:
                continue
            if re.match(r"^[A-Za-z][A-Za-z -]*:", stripped):
                break
            ports.extend(re.findall(r"\d+(?::\d+)?(?:/(?:tcp|udp))?", stripped, re.I))
    if not ports:
        raise PolicyError(f"UFW-профиль «{name}» не раскрывает список портов; проверка безопасного доступа невозможна.")
    return ports


def entry_matches(entry: str, port: int) -> bool:
    entry = entry.removesuffix("(v6)").strip()
    if entry.lower() == "anywhere":
        return True
    for raw in entry.split(","):
        raw = raw.strip()
        match = PORT_ITEM.fullmatch(raw)
        if not match:
            continue
        protocol = (match.group(3) or "tcp").lower()
        if protocol != "tcp":
            continue
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start <= port <= end:
            return True
    return False


def rules_for_port(rules: str, port: int) -> list[tuple[str, str, str]]:
    found = []
    for line in rules.splitlines():
        line = re.sub(r"^\s*\[\s*\d+\]\s*", "", line)
        parts = line.split()
        action_index = next((i for i, part in enumerate(parts) if part.upper() in ACTIONS), None)
        if action_index is None:
            continue
        action = parts[action_index].upper()
        direction = parts[action_index + 1].upper() if action_index + 1 < len(parts) else "IN"
        if direction not in {"IN", "OUT"}:
            direction = "IN"
        if direction != "IN":
            continue
        destination = " ".join(parts[:action_index]).strip()
        destination = re.sub(r"\s+\(v6\)$", "", destination, flags=re.IGNORECASE)
        if not destination:
            raise PolicyError("Не удалось разобрать входящее правило UFW; безопасная проверка остановлена.")
        entries = [destination]
        if destination.lower() != "anywhere" and not any(PORT_ITEM.fullmatch(item.strip()) for item in destination.split(",")):
            entries = resolve_profile(destination)
        if any(entry_matches(item, port) for item in entries):
            source = " ".join(parts[action_index + 2 :])
            found.append((action, destination, source))
    return found



def _port_value_matches(value: str, port: int) -> bool:
    if value == "anywhere":
        return True
    for item in value.split(","):
        item = item.strip()
        match = PORT_ITEM.fullmatch(item)
        if not match:
            return True  # Unknown match syntax: fail closed.
        start = int(match.group(1)); end = int(match.group(2) or start)
        if start <= port <= end:
            return True
    return False


def rule_matches_tcp_port(parts: list[str], port: int) -> bool:
    protocol = ""
    destination_specs: list[tuple[str, bool]] = []
    negated = False
    state_values: set[str] = set()
    input_interface = ""
    i = 2  # Skip -A and chain name.
    while i < len(parts):
        token = parts[i]
        if token == "!":
            negated = True
            i += 1
            continue
        if token in {"-p", "--protocol"} and i + 1 < len(parts):
            protocol = parts[i + 1].lower(); i += 2; continue
        if token in {"-i", "--in-interface"} and i + 1 < len(parts):
            input_interface = parts[i + 1]; i += 2; continue
        if token in {"--ctstate", "--state"} and i + 1 < len(parts):
            state_values.update(parts[i + 1].upper().split(",")); i += 2; continue
        if token in {"--dport", "--destination-port", "--dports"} and i + 1 < len(parts):
            destination_specs.append((parts[i + 1], negated)); negated = False; i += 2; continue
        if token.startswith("--dport=") or token.startswith("--destination-port=") or token.startswith("--dports="):
            destination_specs.append((token.split("=", 1)[1], negated)); negated = False; i += 1; continue
        i += 1

    if protocol and protocol not in {"tcp", "all", "0", "6"}:
        return False
    if "!" in parts:
        return True  # Negated match syntax is uncommon; do not guess its effect.
    if input_interface == "lo":
        return False
    if state_values and (state_values.issubset({"RELATED", "ESTABLISHED"}) or state_values == {"INVALID"}):
        return False
    if not destination_specs:
        return True
    for value, is_negated in destination_specs:
        matches = _port_value_matches(value, port)
        if is_negated:
            if not matches:
                return True
        elif matches:
            return True
    return False


def runtime_matches(port: int, ipv6: bool) -> list[tuple[str, str, str]]:
    binary = "ip6tables-save" if ipv6 else "iptables-save"
    try:
        saved = command(binary, "-t", "filter")
    except PolicyError as exc:
        if ipv6 and "IPV6=yes" not in Path("/etc/default/ufw").read_text(errors="ignore"):
            return []
        raise PolicyError(f"Не удалось проверить активные правила {binary}: {exc}") from exc
    chains: set[str] = set()
    rules: list[tuple[str, list[str], str]] = []
    for line in saved.splitlines():
        if line.startswith(":"):
            chain = line[1:].split(None, 1)[0]
            chains.add(chain)
        elif line.startswith("-A "):
            try:
                parts = shlex.split(line)
            except ValueError as exc:
                raise PolicyError(f"Не удалось разобрать активное правило firewall: {line}") from exc
            if len(parts) < 4:
                continue
            chain = parts[1]
            target = ""
            for i, token in enumerate(parts[:-1]):
                if token in {"-j", "--jump"}:
                    target = parts[i + 1].upper(); break
            if target:
                rules.append((chain, parts, target))
    adjacency: dict[str, set[str]] = {}
    for chain, _, target in rules:
        if target in chains:
            adjacency.setdefault(chain, set()).add(target)
    reachable = {"INPUT"}
    pending = ["INPUT"]
    while pending:
        chain = pending.pop()
        for target in adjacency.get(chain, set()):
            if target not in reachable:
                reachable.add(target); pending.append(target)
    matches = []
    for chain, parts, target in rules:
        if chain not in reachable or target not in {"ACCEPT", "DROP", "REJECT"}:
            continue
        if chain in {"ufw-not-local", "ufw-skip-to-policy-input", "ufw-user-limit", "ufw-user-limit-accept", "ufw-reject-input"} and target in {"DROP", "REJECT"}:
            continue
        if not rule_matches_tcp_port(parts, port):
            continue
        action = "ALLOW" if target == "ACCEPT" else target
        matches.append((action, f"runtime:{chain}", " ".join(parts[2:])))
    return matches

def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in {"check-denied", "check-port"}:
        print("Использование: ufw-port-policy.py check-denied PORT | check-port PORT", file=sys.stderr)
        return 2
    try:
        port = int(sys.argv[2])
        if not 1 <= port <= 65535:
            raise PolicyError("Некорректный номер порта.")
        _, rules = ufw_state()
        matches = rules_for_port(rules, port)
        matches.extend(runtime_matches(port, ipv6=False))
        if re.search(r"(?m)^IPV6=yes$", Path("/etc/default/ufw").read_text(errors="ignore")):
            matches.extend(runtime_matches(port, ipv6=True))
        if sys.argv[1] == "check-denied":
            unsafe = [(action, target, source) for action, target, source in matches if action in {"ALLOW", "LIMIT"}]
            if unsafe:
                details = "; ".join(f"{action} {target} {source}" for action, target, source in unsafe)
                raise PolicyError(f"Порт {port}/tcp уже разрешён входящим правилом UFW: {details}. Удалите или сузьте это правило вручную.")
            print(f"UFW: входящий {port}/tcp закрыт постоянными правилами.")
        else:
            denied = [(action, target, source) for action, target, source in matches if action in {"DENY", "REJECT"}]
            if denied:
                details = "; ".join(f"{action} {target} {source}" for action, target, source in denied)
                raise PolicyError(f"UFW блокирует порт {port}/tcp: {details}. Исправьте правило перед установкой.")
            if any(action in {"ALLOW", "LIMIT"} for action, _, _ in matches):
                print("already-allowed")
            else:
                print("needs-allow")
        return 0
    except (ValueError, PolicyError) as exc:
        print(f"Ошибка политики UFW: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

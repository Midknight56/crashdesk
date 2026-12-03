# SPDX-License-Identifier: Apache-2.0
"""Shared, in-memory report. Addresses are absolute target addresses."""
from dataclasses import dataclass, field


@dataclass
class Frame:
    pc: int
    function: str | None = None
    file: str | None = None
    line: int | None = None


@dataclass
class Registers:
    pc: int
    sp: int
    dwarf: dict[int, int] = field(default_factory=dict)


@dataclass
class Thread:
    tid: int
    registers: Registers
    frames: list[Frame] = field(default_factory=list)


@dataclass
class Module:
    path: str
    base: int
    build_id: str | None


@dataclass
class Memory:
    address: int
    data: bytes


@dataclass
class Crash:
    arch: str
    signal: int
    thread_count: int
    fault_tid: int
    fault_address: int | None
    threads: list[Thread]
    modules: list[Module] = field(default_factory=list)
    memory: list[Memory] = field(default_factory=list)
    log_tail: str = ""
    device_id: str | None = None
    crash_id: str | None = None
    signal_code: int | None = None
    stack_low: int | None = None
    stack_high: int | None = None

    @property
    def idempotency_key(self) -> str | None:
        if self.device_id is None or self.crash_id is None:
            return None
        return f"{self.device_id}:{self.crash_id}"

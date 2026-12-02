import argparse
from pathlib import Path
from struct import iter_unpack, unpack_from


NOTE_NAMES = {
    6: "QNT_CORE_SYSINFO", 7: "QNT_CORE_INFO", 8: "QNT_CORE_STATUS",
    9: "QNT_CORE_GREG", 10: "QNT_CORE_FPREG", 11: "QNT_LINK_MAP",
}
# Register numbers used by DWARF on x86-64, in QNX greg order.
REGISTER_ORDER = (5, 4, 1, 10, 8, 9, 0, 3, 6, 2, 11, 12, 13, 14, 15, 16)


def read_modules(desc):
    # sys/qnx_linkmap_note.h: header, r_debug, link maps, strings, build IDs.
    version, maps_size, strings_size, build_id_size = unpack_from("<4I", desc)
    maps_end = 32 + maps_size
    strings_end = maps_end + strings_size
    table_end = ((strings_end + 3) & ~3) + build_id_size if build_id_size else strings_end
    if maps_size < 56 or table_end > len(desc):
        raise ValueError("invalid link map bounds")
    strings = desc[maps_end:strings_end]
    modules = []
    for base, name, _, following, preceding, _, _, path in iter_unpack("<8Q", desc[88:maps_end]):
        if following == preceding == 1:  # Unused link map slot.
            continue
        soname, sep, _ = strings[name:].partition(b"\0")
        filename, path_sep, _ = strings[path:].partition(b"\0")
        if not sep or not path_sep:
            raise ValueError("invalid link map string")
        if filename.endswith(b"/"):
            filename += soname
        modules.append((base, (filename or soname).decode(errors="replace")))
    return version, modules


class Core:
    def __init__(self, path):
        data = Path(path).read_bytes()
        if (len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01"
                or unpack_from("<HH", data, 16) != (4, 62)):
            raise ValueError("expected a little endian x86-64 ELF core")
        phoff, = unpack_from("<Q", data, 32)
        size, count = unpack_from("<HH", data, 54)
        if size != 56 or phoff + size * count > len(data):
            raise ValueError("invalid program header table")
        self.notes, self.loads, self.threads, self.modules = [], [], {}, []
        self.thread_count = self.process_base = None
        thread = None
        for index in range(count):
            kind, _, offset, address, _, length = unpack_from("<II4Q", data, phoff + size * index)
            segment = data[offset:offset + length]
            if kind == 1:
                self.loads.append((address, segment))
            if kind != 4:
                continue
            if len(segment) != length:
                raise ValueError("truncated core note segment")
            cursor = 0
            while cursor < len(segment):
                namesz, descsz, kind = unpack_from("<III", segment, cursor)
                name_start = cursor + 12
                desc_start = name_start + ((namesz + 3) & ~3)
                cursor = desc_start + ((descsz + 3) & ~3)
                if cursor > len(segment):
                    raise ValueError("truncated core note")
                name = segment[name_start:name_start + namesz].rstrip(b"\0")
                desc = segment[desc_start:desc_start + descsz]
                detail = f"{descsz} bytes"
                if name == b"QNX":
                    if kind == 6:  # sys/syspage.h
                        machine, cpus = unpack_from("<2H", desc, 4)
                        detail = f"type={machine} cpus={cpus}"
                    elif kind == 7:  # sys/debug.h
                        pid, = unpack_from("<I", desc)
                        self.process_base, = unpack_from("<Q", desc, 32)
                        self.thread_count, = unpack_from("<I", desc, 104)
                        detail = f"pid={pid} threads={self.thread_count}"
                    elif kind == 8:  # sys/debug.h and sys/siginfo.h
                        tid, = unpack_from("<I", desc, 4)
                        why, = unpack_from("<H", desc, 12)
                        rip, rsp = unpack_from("<QQ", desc, 16)
                        signal, code = unpack_from("<ii", desc, 200)
                        address, = unpack_from("<Q", desc, 232)
                        thread = self.threads[tid] = dict(tid=tid, why=why, signal=signal, code=code,
                                                           address=address, regs={16: rip, 7: rsp})
                        detail = f"tid={tid} why={why} signal={signal}"
                    elif kind == 9 and thread is not None:  # x86_64/context.h
                        regs = dict(zip(REGISTER_ORDER, unpack_from("<16Q", desc)))
                        regs[7], = unpack_from("<Q", desc, 144)
                        thread["regs"] = regs
                        detail = f"tid={thread['tid']} rip={regs[16]:#x} rsp={regs[7]:#x}"
                    elif kind == 10 and thread is not None:  # x86_64/context.h
                        control, status = unpack_from("<HH", desc)
                        detail = f"tid={thread['tid']} control={control:#x} status={status:#x}"
                    elif kind == 11:
                        version, modules = read_modules(desc)
                        self.modules.extend(modules)
                        detail = f"version={version} modules={len(modules)}"
                label = NOTE_NAMES.get(kind, "unknown") if name == b"QNX" else "unknown"
                self.notes.append(f"Note {name.decode(errors='replace')} {kind} {label}: {detail}")

    def fault(self):
        # QNX records the fixture's hardware fault as a signalled stop.
        return next((thread for thread in self.threads.values()
                     if thread["signal"] and (thread["why"] == 2 or
                         (thread["why"] == 1 and thread["code"] > 0
                          and thread["signal"] in (4, 5, 8, 10, 11)))), None)

    def word(self, address):
        for start, data in self.loads:
            if start <= address <= start + len(data) - 8:
                return unpack_from("<Q", data, address - start)[0]
        raise ValueError(f"address {address:#x} is not saved in the core")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("core")
    core = Core(parser.parse_args().core)
    for note in core.notes:
        print(note)
    fault = core.fault()
    if fault:
        print(f"Signal: {fault['signal']}")
        print(f"Fault address: {fault['address']:#x}")
    print(f"Threads: {core.thread_count}")
    for thread in core.threads.values():
        regs = thread["regs"]
        print(f"Thread {thread['tid']}: rip={regs[16]:#x} rsp={regs[7]:#x}")
    for base, path in core.modules:
        print(f"Module {base:#x}: {path}")


if __name__ == "__main__":
    main()

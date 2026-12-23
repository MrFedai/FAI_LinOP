"""Firmware / boot / raw-disk lock (SYS-055, owner 2026-12-22): commands FAI_LinOP never runs.

``CommandRunner.run`` asks ``forbidden_reason`` before every command, in a real run, in a dry run and in the test
runner. Only the argv decides (plus the working directory, for relative paths): a wrong ``mutating`` flag does not
open the lock. Three rules:

- tools that write firmware, UEFI variables, the hardware clock, the boot loader or a partition table / file system
  are refused; forms that only read stay free. Tools with both forms are checked against a list of the READING forms,
  so a writing option nobody listed is refused too;
- file commands (rm, mv, cp, install, tee, truncate, ln, chmod, chown, chattr, dd of=) are refused when what they
  write or delete is in ``/sys/firmware``, ``/boot``, ``/efi`` or ``/dev``; so is grub-mkconfig with such an output
  file (printing the configuration stays free);
- wrappers (sudo, env, timeout …) and ``sh -c "…"`` are looked through.

Free on purpose: package managers and the initramfs tools (mkinitcpio, dracut, update-initramfs), which write
``/boot`` themselves. Not seen by the lock: the content of a script file, symbolic links, shell variables. It stops a
programming mistake; it is not a sandbox.
"""

from __future__ import annotations

import os
import posixpath
import re
import shlex
from collections.abc import Iterable, Sequence

# ------------------------------------------------------------------ tools
# refused whatever the arguments are
ALWAYS: dict[str, str] = {
    "flashrom": "writes the BIOS / UEFI flash chip",
    "grub-install": "installs a boot loader",
    "grub2-install": "installs a boot loader",
    "update-grub": "writes the boot loader's configuration",
    "update-grub2": "writes the boot loader's configuration",
    "wrmsr": "writes CPU registers",
    "wipefs": "erases file system signatures",
    "blkdiscard": "discards a whole block device",
    **dict.fromkeys(("sgdisk", "gdisk", "cgdisk", "sfdisk", "fdisk", "cfdisk", "parted"), "edits partition tables"),
    **dict.fromkeys(("mkfs", "mke2fs", "mkdosfs", "mkntfs"), "formats a file system"),
}
# options that only read: (short letters, long names); any other option of the tool is refused
READ_OPTIONS: dict[str, tuple[str, frozenset[str], str]] = {
    "efibootmgr": ("vVh", frozenset({"verbose", "version", "help"}), "writes UEFI boot entries"),
    "efivar": ("lLpdn", frozenset({"list", "list-guids", "print", "print-decimal", "name", "help", "usage"}),
               "writes UEFI variables"),
    "mokutil": ("lNDthXma", frozenset({
        "list-enrolled", "list-new", "list-delete", "sb-state", "test-key", "help", "pk", "kek", "db", "dbx",
        "list-sbat-revocations", "mok", "mokx", "ca-check", "ignore-keyring", "short", "all"}),
        "changes Secure Boot keys or state"),
    "hwclock": ("rvVhDulfst", frozenset({
        "show", "get", "verbose", "version", "help", "debug", "utc", "localtime", "rtc", "hctosys", "systz", "test",
        "predict", "date", "noadjfile", "directisa"}), "writes the hardware clock"),
}
# sub-commands that only read; no sub-command prints help or the status
_FWUPD_READ = re.compile(r"get-[a-z-]+|security|search|refresh|help")
READ_VERBS: dict[str, tuple[re.Pattern[str], str]] = {
    "fwupdmgr": (_FWUPD_READ, "writes device firmware"),
    "fwupdtool": (_FWUPD_READ, "writes device firmware"),
    "bootctl": (re.compile(r"status|list|is-installed|kernel-identify|kernel-inspect"), "changes the boot loader"),
    "nvme": (re.compile(r"list|list-[a-z-]+|id-[a-z-]+|get-[a-z-]+|show-[a-z-]+|[a-z-]+-log|version|help"),
             "writes to an NVMe drive or its firmware"),
}
HDPARM_WRITES = ("--security-", "--dco-", "--trim-sector-ranges", "--fwdownload", "--sanitize-", "--write-sector",
                 "--repair-sector", "--make-bad-sector")
FIRMWARE_SETUP = "--firmware-setup"
LOCAL_RTC = "set-local-rtc"
SET_TIME = "set-time"
GRUB_CONFIG = frozenset({"grub-mkconfig", "grub2-mkconfig"})  # with -o it writes the boot loader's configuration
# every program name and argument that has no business in FAI_LinOP's source (tests/unit/test_firmware_lock.py)
LOCKED_NAMES: frozenset[str] = frozenset({*ALWAYS, *READ_OPTIONS, *READ_VERBS, "hdparm", "setpci", "dd",
                                          *GRUB_CONFIG, FIRMWARE_SETUP, LOCAL_RTC, SET_TIME})

# ------------------------------------------------------------------ paths
GUARDED: dict[str, str] = {
    "/sys/firmware": "UEFI variables", "/boot": "boot files", "/efi": "boot files", "/dev": "raw device",
}
STREAMS = frozenset({"/dev/null", "/dev/zero", "/dev/full", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/dev/tty"})
# file command -> (short options with a value, long options with a value)
FILE_COMMANDS: dict[str, tuple[str, frozenset[str]]] = {
    "rm": ("", frozenset()),
    "tee": ("", frozenset()),
    "mv": ("St", frozenset({"suffix", "target-directory"})),
    "cp": ("St", frozenset({"suffix", "target-directory"})),
    "ln": ("St", frozenset({"suffix", "target-directory"})),
    "install": ("mogSt", frozenset({"mode", "owner", "group", "suffix", "target-directory", "strip-program"})),
    "truncate": ("sr", frozenset({"size", "reference"})),
    "chmod": ("", frozenset({"reference"})),
    "chown": ("", frozenset({"reference", "from"})),
    "chattr": ("vp", frozenset()),
}

# ------------------------------------------------------------------ wrappers
# wrapper -> (short options with a value, long options with a value, operands before the command)
WRAPPERS: dict[str, tuple[str, frozenset[str], int]] = {
    "sudo": ("ugCcDhpRrTtU", frozenset({"user", "group", "chdir", "host", "prompt", "chroot", "role", "type",
                                        "other-user", "close-from", "command-timeout"}), 0),
    "doas": ("uC", frozenset(), 0),
    "pkexec": ("", frozenset({"user"}), 0),
    "env": ("uCS", frozenset({"unset", "chdir", "split-string"}), 0),
    "nice": ("n", frozenset({"adjustment"}), 0),
    "ionice": ("cnpPu", frozenset({"class", "classdata"}), 0),
    "timeout": ("ks", frozenset({"kill-after", "signal"}), 1),
    "stdbuf": ("ioe", frozenset({"input", "output", "error"}), 0),
    "chroot": ("", frozenset(), 1),
    "systemd-run": ("pEuMHC", frozenset({"property", "setenv", "unit", "description", "slice", "uid", "gid"}), 0),
    "systemd-inhibit": ("", frozenset({"what", "who", "why", "mode"}), 0),
    "xargs": ("aEIdLnPs", frozenset({"arg-file", "delimiter", "max-lines", "max-args", "max-procs"}), 0),
    **dict.fromkeys(("nohup", "setsid", "busybox", "time", "exec", "command"), ("", frozenset(), 0)),
}
SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ksh", "fish", "su", "runuser"})
SHELL_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{"})
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")


def forbidden_reason(argv: Sequence[str], cwd: str | os.PathLike[str] | None = None) -> str | None:
    """Why FAI_LinOP never runs ``argv``, in one line; None when it may run."""
    args, base = list(argv), _base(cwd)
    while args:
        name = posixpath.basename(args[0])
        if name in SHELLS:
            script = _shell_script(args[1:])
            return _check_script(script, base) if script is not None else None
        if name not in WRAPPERS:
            return _check_tool(name, args[1:], base)
        shorts, longs, skip = WRAPPERS[name]
        options, args = _leading_options(args[1:], shorts, longs)
        if name == "command" and {flag for flag, _ in options} & {"v", "V"}:
            return None  # only looks the program up
        for flag, value in options:
            if flag in ("C", "chdir") and name == "env" or flag in ("D", "chdir") and name == "sudo":
                base = _absolute(value, base)
            elif name == "env" and flag in ("S", "split-string"):
                args = [*_words(value), *args]
        while args and _ASSIGNMENT.match(args[0]):  # env / sudo NAME=value
            args = args[1:]
        args = args[skip:]
    return None


# ------------------------------------------------------------------ rules
def _check_tool(name: str, args: list[str], base: str) -> str | None:
    why: str | None = None
    if name in ALWAYS or name.startswith("mkfs."):
        why = ALWAYS.get(name, ALWAYS["mkfs"])
    elif name in READ_OPTIONS:
        shorts, longs, reason = READ_OPTIONS[name]
        if not all(_known_option(a, shorts, longs) for a in args if a.startswith("-") and a != "-"):
            why = reason
    elif name in READ_VERBS:
        pattern, reason = READ_VERBS[name]
        verb = next((a for a in args if not a.startswith("-")), None)
        if verb is not None and not pattern.fullmatch(verb):
            why = reason
    elif name == "hdparm":
        # -N reads the visible size, -Np<sectors> sets it
        if any(a.startswith(HDPARM_WRITES) or (a.startswith("-N") and len(a) > 2) for a in args):
            why = "changes a drive's security, size, firmware or sectors"
    elif name == "setpci":
        if any("=" in a and not a.startswith("-") for a in args):
            why = "writes PCI registers"
    elif name == "timedatectl":
        if LOCAL_RTC in args:
            why = "changes the hardware clock mode"
        elif SET_TIME in args:
            why = "sets the system and the hardware clock"
    elif name == "systemctl":
        # getopt accepts a shortened long option
        if any(len(a) > 3 and FIRMWARE_SETUP.startswith(a.split("=", 1)[0]) for a in args):
            why = "restarts into the firmware setup"
    if why:
        return f"{name} {why}"
    hit = next((h for h in (_guard(p, base, tree, streams) for p, tree, streams in _targets(name, args)) if h), None)
    return f"{name} would change {hit}" if hit else None


def _known_option(arg: str, shorts: str, longs: frozenset[str]) -> bool:
    if arg.startswith("--"):
        return arg == "--" or arg[2:].split("=", 1)[0] in longs
    return all(letter in shorts for letter in arg[1:])


def _targets(name: str, args: list[str]) -> Iterable[tuple[str, bool, bool]]:
    """(path, whole tree?, writing into a stream device is fine?) for everything a file command writes or deletes."""
    if name == "dd":
        return [(a[3:], False, True) for a in args if a.startswith("of=")]
    if name in GRUB_CONFIG:
        options, _ = _parse(args, "o", frozenset({"output"}))
        return [(value, False, True) for flag, value in options if flag in ("o", "output")]
    if name not in FILE_COMMANDS:
        return []
    options, operands = _parse(args, *FILE_COMMANDS[name])
    flags = {flag for flag, _ in options}
    tree = bool(flags & {"r", "R", "recursive"})
    if name in ("rm", "tee", "truncate"):
        return [(p, tree and name == "rm", name != "rm") for p in operands]
    if name in ("chmod", "chown", "chattr"):
        if name == "chattr":
            operands = [p for p in operands if p[:1] not in ("+", "=")]
        elif "reference" not in flags and not (name == "chmod" and flags & set("rwxXstugo")):
            operands = operands[1:]  # the mode / the owner (a mode such as "-w" was read as an option)
        return [(p, tree, False) for p in operands]
    if name == "install" and flags & {"d", "directory"}:
        return [(p, False, False) for p in operands]
    folders = [value for flag, value in options if flag in ("t", "target-directory")]
    written = folders or operands[-1:]
    found = [(p, False, name == "cp") for p in written]
    if name == "mv":  # the source disappears
        found += [(p, True, False) for p in (operands if folders else operands[:-1])]
    return found


def _guard(path: str, base: str, tree: bool, streams: bool) -> str | None:
    """``path`` and what it is when it is guarded (``tree``: also when a guarded folder is below it)."""
    full = _absolute(path, base)
    if full.startswith("/dev/shm/") or (streams and (full in STREAMS or full.startswith("/dev/fd/"))):
        return None
    for root, what in GUARDED.items():
        if full == root or full.startswith(root + "/") or (tree and root.startswith(full.rstrip("/") + "/")):
            return f"{full} ({what})"
    return None


# ------------------------------------------------------------------ parsing
def _base(cwd: str | os.PathLike[str] | None) -> str:
    try:
        here = os.getcwd()
    except OSError:  # the working directory was deleted
        here = "/"
    return _absolute(os.fspath(cwd), here) if cwd is not None else here


def _absolute(path: str, base: str) -> str:
    return "/" + posixpath.normpath(posixpath.join(base, path)).lstrip("/")  # normpath keeps a leading "//"


def _option(args: list[str], i: int, shorts: str, longs: frozenset[str]) -> tuple[list[tuple[str, str]], int]:
    """The option(s) in ``args[i]`` as (name, value) and the index after them (a value may be the next item)."""
    arg = args[i]
    following = args[i + 1] if i + 1 < len(args) else ""
    if arg.startswith("--"):
        name, given, value = arg[2:].partition("=")
        full = [name] if name in longs else [o for o in longs if o.startswith(name)]  # getopt: shortened names
        name = full[0] if len(full) == 1 else name
        if given or name not in longs:
            return [(name, value)], i + 1
        return [(name, following)], i + 2
    found: list[tuple[str, str]] = []
    for at, letter in enumerate(arg[1:], start=1):
        if letter in shorts:
            rest = arg[at + 1:]
            return [*found, (letter, rest or following)], i + (1 if rest else 2)
        found.append((letter, ""))
    return found, i + 1


def _parse(args: list[str], shorts: str, longs: frozenset[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """(options, operands), options anywhere before ``--`` (GNU order)."""
    options: list[tuple[str, str]] = []
    operands: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--":
            return options, operands + args[i + 1:]
        if args[i].startswith("-") and args[i] != "-":
            found, i = _option(args, i, shorts, longs)
            options += found
        else:
            operands.append(args[i])
            i += 1
    return options, operands


def _leading_options(args: list[str], shorts: str, longs: frozenset[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """(options, the rest): a wrapper's own options end at its first operand."""
    options: list[tuple[str, str]] = []
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "--":
            i += 1
            break
        found, i = _option(args, i, shorts, longs)
        options += found
    return options, args[i:]


# ------------------------------------------------------------------ sh -c "…"
def _shell_script(args: list[str]) -> str | None:
    """The command string of ``sh -c "…"``; None for a script file or an interactive shell."""
    for i, arg in enumerate(args):
        if arg.startswith("--command="):
            return arg.split("=", 1)[1]
        if arg == "--command" or re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", arg):
            return next((a for a in args[i + 1:] if not a.startswith("-")), None)
    return None


def _words(text: str, **kwargs: bool) -> list[str]:
    lexer = shlex.shlex(text, posix=True, **kwargs)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # unbalanced quotes: the plain words are still worth a look
        return text.split()


def _check_script(script: str, base: str) -> str | None:
    command: list[str] = []
    words = [*_words(re.sub(r"[\n`]", " ; ", script), punctuation_chars=True), ";"]
    for i, word in enumerate(words):
        if set(word) <= set("();<>|&"):
            if ">" in word:
                hit = _guard(words[i + 1], base, False, True)
                if hit:
                    return f"a shell redirection would change {hit}"
            elif "<" not in word:  # ; & | ( ) end a command
                hit = forbidden_reason(command, base)
                if hit:
                    return hit
                command = []
        elif command or not (word in SHELL_KEYWORDS or _ASSIGNMENT.match(word)):
            command.append(word)
    return None

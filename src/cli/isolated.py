"""Linux CLI fallback for hosts that disable unprivileged user namespaces."""

import ctypes as C
import errno
import socket


class Comparison(C.Structure):
    _fields_ = [
        ("arg", C.c_uint),
        ("op", C.c_int),
        ("a", C.c_uint64),
        ("b", C.c_uint64),
    ]


def restrict_sockets():
    # Allow the filesystem Unix socket to the gateway. Deny creating other
    # sockets, including via io_uring. Failure to load the policy is fatal.
    lib = C.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [C.c_uint32]
    lib.seccomp_init.restype = C.c_void_p
    lib.seccomp_rule_add_array.argtypes = [
        C.c_void_p,
        C.c_uint32,
        C.c_int,
        C.c_uint,
        C.POINTER(Comparison),
    ]
    lib.seccomp_syscall_resolve_name.argtypes = [C.c_char_p]
    lib.seccomp_load.argtypes = [C.c_void_p]
    lib.seccomp_release.argtypes = [C.c_void_p]
    ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError("seccomp init failed")
    try:
        # SCMP_CMP_NE, argument 0 (address family).
        condition = Comparison(0, 1, socket.AF_UNIX, 0)
        for name in (b"socket", b"socketpair", b"io_uring_setup"):
            number = lib.seccomp_syscall_resolve_name(name)
            conditional = name != b"io_uring_setup"
            if number < 0 or lib.seccomp_rule_add_array(
                ctx,
                0x50000 | errno.EPERM,
                number,
                int(conditional),
                C.byref(condition) if conditional else None,
            ):
                raise RuntimeError("seccomp rule unavailable")
        if lib.seccomp_load(ctx):
            raise RuntimeError("seccomp policy not loaded")
    finally:
        lib.seccomp_release(ctx)


if __name__ == "__main__":
    restrict_sockets()
    from src.cli.main import main

    raise SystemExit(main())

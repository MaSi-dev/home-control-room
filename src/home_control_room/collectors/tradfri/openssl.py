"""The functions of OpenSSL that we call, with their exact types.

Python cannot encrypt single packets (DTLS) itself, so we call the library of the system. For a
wrong type, `ctypes` gives no error but damages the memory. So this table is the only place with
types, and `load` returns only functions that are in it.

A pointer from OpenSSL is a number here, or None if OpenSSL could not create the object.
"""

import ctypes
import functools
import sys
from ctypes import c_char_p, c_int, c_long, c_size_t, c_uint, c_uint64, c_ushort, c_void_p
from types import SimpleNamespace

from home_control_room.mqtt import SettingsError

# The program on the Pi runs on Linux. A Mac is only for the development, with Homebrew's library.
# The one of macOS itself would end the program at once.
NAME = "/opt/homebrew/opt/openssl@3/lib/lib{}.3.dylib" if sys.platform == "darwin" else "lib{}.so.3"

# Numbers from the header files ssl.h, bio.h and dtls1.h.
DTLS_1_2 = 0xFEFD
SET_MIN_VERSION, SET_MAX_VERSION, HANDLE_TIMEOUT = 123, 124, 74
SET_PEER = 32
WANT_READ, WANT_WRITE = 2, 3
ALLOW_OLD_SERVER = 1 << 2
NO_RENEGOTIATION = 1 << 30

# OpenSSL asks these for the key. All texts are addresses here, because Python would copy a text
# until its first zero, and nobody promises that there is one.
#   connection, hint of the server, identity (to fill in), its size, key (to fill in), its size
CLIENT_KEY = ctypes.CFUNCTYPE(c_uint, c_void_p, c_void_p, c_void_p, c_uint, c_void_p, c_uint)
#   connection, identity of the client, key (to fill in), its size
SERVER_KEY = ctypes.CFUNCTYPE(c_uint, c_void_p, c_void_p, c_void_p, c_uint)

# Name: (type of the result, types of the arguments)
_CRYPTO = {
    "ERR_clear_error": (None, []),
    "BIO_new_dgram": (c_void_p, [c_int, c_int]),
    "BIO_ctrl": (c_long, [c_void_p, c_int, c_long, c_void_p]),
    "BIO_ADDR_new": (c_void_p, []),
    "BIO_ADDR_free": (None, [c_void_p]),
    "BIO_ADDR_rawmake": (c_int, [c_void_p, c_int, c_char_p, c_size_t, c_ushort]),
    # Only for the simulator.
    "BIO_s_mem": (c_void_p, []),
    "BIO_new": (c_void_p, [c_void_p]),
    "BIO_free": (c_int, [c_void_p]),
    "BIO_read": (c_int, [c_void_p, c_void_p, c_int]),
    "BIO_write": (c_int, [c_void_p, c_char_p, c_int]),
}
_SSL = {
    "DTLS_client_method": (c_void_p, []),
    "SSL_CTX_new": (c_void_p, [c_void_p]),
    "SSL_CTX_free": (None, [c_void_p]),
    "SSL_CTX_ctrl": (c_long, [c_void_p, c_int, c_long, c_void_p]),
    "SSL_CTX_set_options": (c_uint64, [c_void_p, c_uint64]),
    "SSL_CTX_set_cipher_list": (c_int, [c_void_p, c_char_p]),
    "SSL_CTX_set_psk_client_callback": (None, [c_void_p, CLIENT_KEY]),
    "SSL_new": (c_void_p, [c_void_p]),
    "SSL_free": (None, [c_void_p]),
    "SSL_set_bio": (None, [c_void_p, c_void_p, c_void_p]),
    "SSL_ctrl": (c_long, [c_void_p, c_int, c_long, c_void_p]),
    "SSL_connect": (c_int, [c_void_p]),
    "SSL_read": (c_int, [c_void_p, c_void_p, c_int]),
    "SSL_write": (c_int, [c_void_p, c_char_p, c_int]),
    "SSL_shutdown": (c_int, [c_void_p]),
    "SSL_get_error": (c_int, [c_void_p, c_int]),
    "SSL_get_version": (c_char_p, [c_void_p]),
    "SSL_get_current_cipher": (c_void_p, [c_void_p]),
    "SSL_CIPHER_get_name": (c_char_p, [c_void_p]),
    # Only for the simulator.
    "DTLS_server_method": (c_void_p, []),
    "SSL_CTX_set_psk_server_callback": (None, [c_void_p, SERVER_KEY]),
    "SSL_accept": (c_int, [c_void_p]),
    "SSL_get_psk_identity": (c_char_p, [c_void_p]),
}


@functools.cache
def load() -> SimpleNamespace:
    """Return all functions of the tables above."""
    functions = SimpleNamespace()
    for name, table in (("crypto", _CRYPTO), ("ssl", _SSL)):
        try:
            library = ctypes.CDLL(NAME.format(name))
            for function_name, (result, arguments) in table.items():
                function = getattr(library, function_name)
                function.restype, function.argtypes = result, arguments
                setattr(functions, function_name, function)
        except (OSError, AttributeError):
            raise SettingsError(f"OpenSSL 3 is missing or not complete: lib{name}") from None
    return functions

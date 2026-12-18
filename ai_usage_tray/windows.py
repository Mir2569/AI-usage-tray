"""Windows の常駐インスタンスとログイン起動を管理する。"""
import ctypes
import sys
import winreg
from contextlib import contextmanager
from ctypes import wintypes

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "AIUsageTray"
MUTEX = "AIUsageTray.SingleInstance"


@contextmanager
def tray_instance(name=MUTEX):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    handle = create(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def registered_command():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, NAME)[0]
    except FileNotFoundError:
        return ""


def startup_enabled():
    return registered_command().casefold() == f'"{sys.executable}"'.casefold()


def set_startup(enabled):
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{sys.executable}"')
    elif startup_enabled():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, NAME)

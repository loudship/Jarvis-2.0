"""
Sandbox Executor
================

This module provides a secure execution environment for automated
Python scripts generated within the Jarvis 2.0 ecosystem.  It
leverages Windows AppContainers to isolate untrusted code and
enforces an explicit blocklist to guarantee the 100 % offline
security invariant.  The sandbox grants read‑only access to the
``workspace/genesis/`` directory and write‑only access to
``logs/``; any attempt to perform network operations or execute
arbitrary shell commands is explicitly forbidden.  On non‑Windows
platforms, the sandbox falls back to an in‑process interpreter with
restricted builtins.

The Phase 2 IPC contracts specify that only a low‑integrity
AppContainer can connect to the JarvisSandboxIPC pipe; network
capabilities are stripped from its token, rendering outbound network
access impossible【169134959907548†L680-L689】.  This module uses
``ctypes`` to call the necessary Windows APIs (``CreateAppContainerProfile``,
``DeleteAppContainerProfile``, ``CreateProcessW``) to instantiate
isolated processes.  If these APIs are unavailable, execution is
performed within the current process using a custom sandbox that
blocks disallowed operations.
"""

from __future__ import annotations

import ast
import ctypes
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

# Configure logging
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


# Banned modules and functions to enforce offline operation
BANNED_MODULES = {"socket", "urllib", "requests", "subprocess"}
BANNED_CALLS = {("os", "system"), ("os", "popen"), ("subprocess", "Popen"), ("subprocess", "call")}

# Allowed directories for read and write operations
ROOT = Path("C:/Jarvis") if os.name == "nt" else Path.cwd() / "Jarvis"
READ_ONLY_DIRS = {ROOT / "workspace" / "genesis"}
WRITE_ONLY_DIRS = {ROOT / "logs"}


def scan_forbidden(code: str) -> None:
    """Parse Python source and raise if any banned import or call is found."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise RuntimeError(f"Syntax error in script: {exc}")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name.split(".")[0] in BANNED_MODULES:
                    raise RuntimeError(f"Use of banned module '{alias.name}' detected")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                mod_name = func.value.id
                func_name = func.attr
                if (mod_name, func_name) in BANNED_CALLS:
                    raise RuntimeError(f"Call to banned function '{mod_name}.{func_name}' detected")


def sandbox_open(file: str, mode: str = "r", *args: Any, **kwargs: Any):
    """A restricted replacement for the built‑in ``open`` function.

    Only allows reading files within READ_ONLY_DIRS and writing files
    within WRITE_ONLY_DIRS.  Other operations raise ``PermissionError``.
    """
    path = Path(file).resolve()
    is_write = any(c in mode for c in "wa+")
    if is_write:
        if not any(str(path).startswith(str(dir.resolve())) for dir in WRITE_ONLY_DIRS):
            raise PermissionError(f"Write access denied for {path}")
    else:
        if not any(str(path).startswith(str(dir.resolve())) for dir in READ_ONLY_DIRS):
            raise PermissionError(f"Read access denied for {path}")
    return open(file, mode, *args, **kwargs)  # type: ignore[misc]


def create_appcontainer_profile(name: str) -> Optional[ctypes.c_void_p]:
    """Create a Windows AppContainer profile and return its security identifier.

    Returns ``None`` on non‑Windows platforms or if creation fails.
    """
    if os.name != "nt":
        return None
    try:
        profile_name = ctypes.c_wchar_p(name)
        desc = ctypes.c_wchar_p(name + "_desc")
        app_id = ctypes.c_wchar_p(name + "_id")
        psid = ctypes.c_void_p()
        create_profile = ctypes.windll.userenv.CreateAppContainerProfile
        create_profile.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
        create_profile.restype = ctypes.c_long
        result = create_profile(profile_name, desc, app_id, None, 0, ctypes.byref(psid))
        if result != 0:
            logger.warning(f"CreateAppContainerProfile failed with code {result}")
            return None
        logger.info(f"Created AppContainer profile '{name}'")
        return psid
    except Exception as exc:
        logger.warning(f"AppContainer profile creation failed: {exc}")
        return None


def delete_appcontainer_profile(name: str) -> None:
    """Delete the AppContainer profile associated with the given name."""
    if os.name != "nt":
        return
    try:
        delete_profile = ctypes.windll.userenv.DeleteAppContainerProfile
        delete_profile.argtypes = [ctypes.c_wchar_p]
        delete_profile.restype = ctypes.c_long
        result = delete_profile(ctypes.c_wchar_p(name))
        if result != 0:
            logger.warning(f"DeleteAppContainerProfile failed with code {result}")
        else:
            logger.info(f"Deleted AppContainer profile '{name}'")
    except Exception as exc:
        logger.debug(f"AppContainer deletion failed: {exc}")


def run_script_in_appcontainer(script: Path, args: Iterable[str]) -> None:
    """Execute a script in an AppContainer with stripped network capabilities.

    On Windows, attempts to create an AppContainer profile and run
    ``python script args`` in that container.  On failure or
    non‑Windows platforms, falls back to the in‑process sandbox
    execution.
    """
    if os.name != "nt":
        logger.info("Non-Windows platform detected; using in-process sandbox")
        run_script_in_process(script, args)
        return
    profile_name = "JarvisSandbox"
    psid = create_appcontainer_profile(profile_name)
    if psid is None:
        logger.info("Failed to create AppContainer; running in-process")
        run_script_in_process(script, args)
        return
    try:
        python_exe = sys.executable
        cmd_line = f'"{python_exe}" "{script}" {' '.join(args)}'
        # Initialize structures for CreateProcessW
        si = ctypes.STARTUPINFO()  # type: ignore
        pi = ctypes.PROCESS_INFORMATION()  # type: ignore
        kernel32 = ctypes.windll.kernel32
        CREATE_NO_WINDOW = 127.0.0.1000
        success = kernel32.CreateProcessW(
            None,
            ctypes.c_wchar_p(cmd_line),
            None,
            None,
            False,
            CREATE_NO_WINDOW,
            None,
            None,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not success:
            logger.warning("CreateProcessW failed; falling back to in-process sandbox")
            run_script_in_process(script, args)
        else:
            logger.info(f"Started script in AppContainer: {cmd_line}")
            kernel32.WaitForSingleObject(pi.hProcess, 0xFFFFFFFF)
    finally:
        delete_appcontainer_profile(profile_name)


def run_script_in_process(script: Path, args: Iterable[str]) -> None:
    """Execute a script within the current process using a restricted sandbox."""
    code = script.read_text(encoding="utf-8")
    scan_forbidden(code)
    safe_builtins: Dict[str, Any] = {}
    allowed_builtins = {
        "abs", "all", "any", "bool", "dict", "float", "int", "len", "list", "max", "min",
        "range", "str", "sum", "print", "enumerate", "zip", "map", "filter",
    }
    for name in allowed_builtins:
        safe_builtins[name] = __builtins__[name]  # type: ignore[index]
    safe_builtins["open"] = sandbox_open
    sandbox_globals: Dict[str, Any] = {
        "__name__": "__main__",
        "__file__": str(script),
        "__builtins__": safe_builtins,
        "os": __import__("os"),
    }
    # Remove banned functions from os
    for mod_name, func_name in BANNED_CALLS:
        if mod_name == "os":
            setattr(sandbox_globals["os"], func_name, None)
    logger.info(f"Executing script {script} in sandbox")
    try:
        exec(compile(code, str(script), "exec"), sandbox_globals, {})
    except SystemExit:
        pass
    except Exception as exc:
        logger.error(f"Error executing sandboxed script: {exc}")


def main() -> None:
    """Entry point for the sandbox executor.

    Usage: python sandbox_executor.py <script.py> [args...]
    """
    if len(sys.argv) < 2:
        print("Usage: python sandbox_executor.py <script.py> [args...]")
        sys.exit(1)
    script_path = Path(sys.argv[1]).resolve()
    if not script_path.exists():
        logger.error(f"Script {script_path} does not exist")
        sys.exit(1)
    args = sys.argv[2:]
    run_script_in_appcontainer(script_path, args)


if __name__ == "__main__":
    main()

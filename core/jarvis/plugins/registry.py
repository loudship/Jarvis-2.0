from __future__ import annotations

import importlib.util
import inspect
import logging
from pathlib import Path
from typing import Any

from core.jarvis.plugins.base import BaseNodePlugin

logger = logging.getLogger("Node_Plugin_Registry")

PLUGIN_ROOT = Path(__file__).resolve().parent
SKIP_FILES = frozenset({"__init__.py", "base.py", "registry.py"})

_PLUGIN_CACHE: dict[str, dict[str, BaseNodePlugin]] = {}
_PLUGIN_ERRORS: dict[str, tuple[str, ...]] = {}


def _normalize_root(plugin_root: str | Path | None = None) -> Path:
    return Path(plugin_root or PLUGIN_ROOT).expanduser().resolve()


def _cache_key(root: Path) -> str:
    return str(root).lower()


def _iter_candidate_files(root: Path):
    if not root.exists():
        return
    for file_path in sorted(root.rglob("*.py")):
        relative_parts = file_path.relative_to(root).parts
        if any(part == "__pycache__" for part in relative_parts):
            continue
        if file_path.name in SKIP_FILES or file_path.name.startswith("_"):
            continue
        if any(part.startswith("_") for part in relative_parts[:-1]):
            continue
        yield file_path


def _module_name(root: Path, file_path: Path) -> str:
    root_token = abs(hash(str(root)))
    rel = file_path.relative_to(root).with_suffix("")
    parts = [part.replace("-", "_") for part in rel.parts]
    return ".".join([f"jarvis_dynamic_nodes_{root_token}", *parts])


def _load_module(root: Path, file_path: Path):
    module_name = _module_name(root, file_path)
    spec = importlib.util.spec_from_file_location(module_name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to build import spec for {file_path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_node_plugins(
    *,
    force_reload: bool = False,
    plugin_root: str | Path | None = None,
) -> dict[str, BaseNodePlugin]:
    root = _normalize_root(plugin_root)
    cache_key = _cache_key(root)
    if not force_reload and cache_key in _PLUGIN_CACHE:
        return dict(_PLUGIN_CACHE[cache_key])

    discovered: dict[str, BaseNodePlugin] = {}
    errors: list[str] = []

    for file_path in _iter_candidate_files(root) or ():
        try:
            module = _load_module(root, file_path)
        except Exception as exc:
            message = f"Failed to load node plugin module {file_path}: {exc}"
            logger.error(message)
            errors.append(message)
            continue

        for _, candidate in inspect.getmembers(module, inspect.isclass):
            if candidate is BaseNodePlugin or not issubclass(candidate, BaseNodePlugin):
                continue
            if candidate.__module__ != module.__name__:
                continue
            try:
                plugin = candidate()
                plugin.validate()
            except Exception as exc:
                message = f"Failed to initialize node plugin {candidate.__name__} from {file_path}: {exc}"
                logger.error(message)
                errors.append(message)
                continue

            template_id = str(plugin.template_id or "").strip()
            if template_id in discovered:
                message = f"Duplicate node plugin template_id '{template_id}' ignored from {file_path}."
                logger.error(message)
                errors.append(message)
                continue
            discovered[template_id] = plugin

    ordered = dict(
        sorted(
            discovered.items(),
            key=lambda item: (int(getattr(item[1], "sort_order", 100)), str(item[1].title).lower(), item[0]),
        )
    )
    _PLUGIN_CACHE[cache_key] = ordered
    _PLUGIN_ERRORS[cache_key] = tuple(errors)
    return dict(ordered)


def get_plugin_errors(*, plugin_root: str | Path | None = None) -> tuple[str, ...]:
    root = _normalize_root(plugin_root)
    cache_key = _cache_key(root)
    if cache_key not in _PLUGIN_CACHE:
        load_node_plugins(plugin_root=root)
    return _PLUGIN_ERRORS.get(cache_key, ())


def clear_plugin_registry_cache(*, plugin_root: str | Path | None = None) -> None:
    if plugin_root is None:
        _PLUGIN_CACHE.clear()
        _PLUGIN_ERRORS.clear()
        return
    root = _normalize_root(plugin_root)
    cache_key = _cache_key(root)
    _PLUGIN_CACHE.pop(cache_key, None)
    _PLUGIN_ERRORS.pop(cache_key, None)


def iter_node_plugins(
    *,
    force_reload: bool = False,
    plugin_root: str | Path | None = None,
) -> tuple[BaseNodePlugin, ...]:
    return tuple(load_node_plugins(force_reload=force_reload, plugin_root=plugin_root).values())


def get_node_plugin(template_id: str, *, force_reload: bool = False) -> BaseNodePlugin:
    try:
        return load_node_plugins(force_reload=force_reload)[str(template_id)]
    except KeyError as exc:
        raise ValueError(f"Unknown node template '{template_id}'.") from exc


__all__ = [
    "PLUGIN_ROOT",
    "clear_plugin_registry_cache",
    "get_node_plugin",
    "get_plugin_errors",
    "iter_node_plugins",
    "load_node_plugins",
]

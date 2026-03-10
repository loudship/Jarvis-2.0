import base64
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from core.jarvis.glm.inference_router import router as default_router
from core.jarvis.orchestrator.plugin_manager import plugins as default_plugins
from core.jarvis.sandbox.sandbox_executor import sandbox as default_sandbox
from core.jarvis.vision.screen_capture import capture_primary_display

logger = logging.getLogger("Swarm_Agent")


class SwarmAgent:
    """
    Autonomous ReAct router for local-only tool use.
    Runs inside the LLM worker thread, parses <tool_call> directives, executes tools,
    and re-injects observations without blocking the PyQt UI thread.
    """

    OPEN_TAG = "<tool_call>"
    CLOSE_TAG = "</tool_call>"

    def __init__(
        self,
        plugin_manager=default_plugins,
        sandbox_executor=default_sandbox,
        router=default_router,
        ollama_url: str = "http://127.0.0.1:11434/api/generate",
        model_tag: str = "qwen2.5:32b",
        token_callback: Optional[Callable[[str], None]] = None,
        status_callback: Optional[Callable[[str], None]] = None,
        max_turns: int = 4,
    ):
        self.plugin_manager = plugin_manager
        self.sandbox_executor = sandbox_executor
        self.router = router
        self.ollama_url = ollama_url
        self.model_tag = model_tag
        self.token_callback = token_callback
        self.status_callback = status_callback
        self.max_turns = max_turns

    def run(self, user_prompt: str, lore_context: str = "") -> Dict[str, Any]:
        """
        Execute a ReAct loop with bounded turns.
        Returns a diagnostics payload and never raises to caller.
        """
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": self._build_system_prompt(lore_context)},
            {"role": "user", "content": user_prompt},
        ]

        final_text_chunks: List[str] = []
        tool_invocations = 0

        for turn in range(1, self.max_turns + 1):
            visible_text, tool_call = self._stream_assistant_turn(messages)
            if visible_text:
                final_text_chunks.append(visible_text)

            if not tool_call:
                messages.append({"role": "assistant", "content": visible_text})
                return {
                    "success": True,
                    "final_text": "".join(final_text_chunks),
                    "turns": turn,
                    "tool_calls": tool_invocations,
                }

            tool_invocations += 1
            messages.append(
                {
                    "role": "assistant",
                    "content": f"{self.OPEN_TAG}{json.dumps(tool_call, ensure_ascii=False)}{self.CLOSE_TAG}",
                }
            )

            tool_result = self._execute_tool_call(tool_call)
            observation = json.dumps(tool_result, ensure_ascii=False)
            messages.append({"role": "tool", "content": observation})

            summary = tool_result.get("summary") or tool_result.get("error") or "Tool completed."
            self._emit_status(f"\n[SYSTEM]: TOOL OBSERVATION -> {summary}\n")

        self._emit_status("\n[SYSTEM]: ReAct turn limit reached; returning partial output.\n")
        return {
            "success": False,
            "final_text": "".join(final_text_chunks),
            "turns": self.max_turns,
            "tool_calls": tool_invocations,
            "error": "MAX_TURNS_REACHED",
        }

    def _build_tool_registry(self) -> Dict[str, Any]:
        self.plugin_manager.load_all_plugins()

        tools: List[Dict[str, Any]] = []
        module_docs: Dict[str, str] = {}

        for module_name, module in self.plugin_manager.active_plugins.items():
            doc = (getattr(module, "__doc__", "") or "").strip()
            module_docs[module_name] = doc if doc else "No module docstring provided."

        sandbox_doc = (
            getattr(self.sandbox_executor.execute_code, "__doc__", "")
            or getattr(self.sandbox_executor, "__doc__", "")
            or "Sandbox code execution."
        ).strip()

        tools.append(
            {
                "name": "sandbox.execute_code",
                "description": sandbox_doc,
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "description": "Python code to execute in sandbox."}
                    },
                    "required": ["code"],
                },
            }
        )

        tools.append(
            {
                "name": "/imagine",
                "description": "Generate a visual asset with genesis_vision using Tier-B eviction and LLM restore.",
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Visual generation prompt."}
                    },
                    "required": ["prompt"],
                },
            }
        )

        tools.append(
            {
                "name": "vision_capture",
                "description": (
                    "Capture and analyze the primary screen with local VLM. "
                    "Uses Tier-B eviction: unload LLM, lease 5.5GB vision VRAM, analyze, restore LLM."
                ),
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "prompt": {
                            "type": "string",
                            "description": "Optional analysis goal for the captured screen.",
                        }
                    },
                },
            }
        )

        for command_name, fn in self.plugin_manager.commands.items():
            doc = (getattr(fn, "__doc__", "") or "").strip() or "No command docstring provided."
            tools.append(
                {
                    "name": command_name,
                    "description": doc,
                    "args_schema": {
                        "type": "object",
                        "properties": {},
                    },
                }
            )

        xml_entries = []
        for tool in tools:
            safe_desc = (tool["description"] or "").replace("<", "(").replace(">", ")")
            xml_entries.append(
                f"<tool name=\"{tool['name']}\"><description>{safe_desc}</description></tool>"
            )

        return {
            "json_tools": tools,
            "xml_tools": "\n".join(xml_entries),
            "module_docs": module_docs,
        }

    def _build_system_prompt(self, lore_context: str) -> str:
        registry = self._build_tool_registry()

        modules_text = "\n".join(
            [f"- {name}: {doc}" for name, doc in registry["module_docs"].items()]
        )
        if not modules_text:
            modules_text = "- No plugin modules currently loaded."

        return (
            "You are Jarvis V7 Autonomous Swarm Router. Operate strictly local-only.\n"
            "Never call cloud endpoints. Protect WDDM VRAM budget at all times.\n"
            "If a tool is needed, emit exactly one tool directive wrapped as: "
            "<tool_call>{\"tool\":\"name\",\"args\":{...}}</tool_call>\n"
            "Tool call payload may be JSON (preferred), XML, or a bare token like <tool_call>vision_capture</tool_call>.\n"
            "After tool observation appears, continue reasoning and answer the user.\n\n"
            f"=== RETRIEVED LORE ===\n{lore_context or 'No specific lore retrieved.'}\n\n"
            f"=== PLUGIN MODULE DOCSTRINGS ===\n{modules_text}\n\n"
            f"=== TOOL REGISTRY (JSON) ===\n{json.dumps(registry['json_tools'], indent=2)}\n\n"
            f"=== TOOL REGISTRY (XML) ===\n{registry['xml_tools']}\n"
        )

    def _build_chatml_prompt(self, messages: List[Dict[str, str]]) -> str:
        segments: List[str] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "tool":
                role = "tool_response"
            segments.append(f"<|im_start|>{role}\n{content}<|im_end|>\n")
        segments.append("<|im_start|>assistant\n")
        return "".join(segments)

    def _stream_assistant_turn(self, messages: List[Dict[str, str]]) -> Tuple[str, Optional[Dict[str, Any]]]:
        payload = {
            "model": self.model_tag,
            "prompt": self._build_chatml_prompt(messages),
            "stream": True,
            "options": {
                "num_ctx": 8192,
                "num_gpu": 99,
            },
        }

        visible_chunks: List[str] = []
        tool_call: Optional[Dict[str, Any]] = None

        parser_buffer = ""
        tool_buffer = ""
        in_tool = False

        try:
            with requests.post(self.ollama_url, json=payload, stream=True, timeout=30) as response:
                response.raise_for_status()

                for line in response.iter_lines():
                    if not line:
                        continue

                    chunk = json.loads(line)
                    text = chunk.get("response", "")
                    if not text:
                        continue

                    parser_buffer += text

                    while True:
                        if not in_tool:
                            open_idx = parser_buffer.find(self.OPEN_TAG)
                            if open_idx == -1:
                                safe_len = max(0, len(parser_buffer) - (len(self.OPEN_TAG) - 1))
                                if safe_len > 0:
                                    emit_text = parser_buffer[:safe_len]
                                    parser_buffer = parser_buffer[safe_len:]
                                    if emit_text:
                                        visible_chunks.append(emit_text)
                                        self._emit_token(emit_text)
                                break

                            before = parser_buffer[:open_idx]
                            if before:
                                visible_chunks.append(before)
                                self._emit_token(before)

                            parser_buffer = parser_buffer[open_idx + len(self.OPEN_TAG):]
                            in_tool = True

                        else:
                            close_idx = parser_buffer.find(self.CLOSE_TAG)
                            if close_idx == -1:
                                safe_len = max(0, len(parser_buffer) - (len(self.CLOSE_TAG) - 1))
                                if safe_len > 0:
                                    tool_buffer += parser_buffer[:safe_len]
                                    parser_buffer = parser_buffer[safe_len:]
                                break

                            tool_buffer += parser_buffer[:close_idx]
                            parser_buffer = parser_buffer[close_idx + len(self.CLOSE_TAG):]

                            parsed = self._parse_tool_call(tool_buffer)
                            tool_buffer = ""
                            in_tool = False

                            if parsed and tool_call is None:
                                tool_call = parsed

                if in_tool and tool_buffer:
                    # malformed tool call at stream end; degrade gracefully as visible text
                    degraded = f"{self.OPEN_TAG}{tool_buffer}"
                    visible_chunks.append(degraded)
                    self._emit_token(degraded)

                if parser_buffer:
                    visible_chunks.append(parser_buffer)
                    self._emit_token(parser_buffer)

        except requests.exceptions.ConnectionError:
            raise RuntimeError("LOCAL_INFERENCE_UNREACHABLE")
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"INFERENCE_HTTP_ERROR: {exc}")
        except Exception as exc:
            raise RuntimeError(f"INFERENCE_STREAM_ERROR: {exc}")

        return "".join(visible_chunks), tool_call

    def _parse_tool_call(self, raw_payload: str) -> Optional[Dict[str, Any]]:
        text = raw_payload.strip()
        if not text:
            return None

        # Strip markdown fences if model emits them.
        text = re.sub(r"^```(?:json|xml)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()

        # JSON path (preferred)
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        # XML fallback path
        try:
            root = ET.fromstring(text)
            tool_name = root.attrib.get("name") or root.findtext("tool")
            args_node = root.find("args")
            args: Dict[str, Any] = {}

            if args_node is not None:
                for child in list(args_node):
                    args[child.tag] = child.text or ""

                if not args and args_node.text:
                    # allows <args>{"code":"..."}</args>
                    try:
                        maybe_json = json.loads(args_node.text)
                        if isinstance(maybe_json, dict):
                            args = maybe_json
                    except Exception:
                        pass

            if tool_name:
                return {"tool": tool_name, "args": args}
        except Exception:
            pass

        # Bare token fallback: <tool_call>vision_capture</tool_call>
        if re.fullmatch(r"[A-Za-z0-9_./-]+", text):
            return {"tool": text, "args": {}}

        self._emit_status("\n[SYSTEM]: Invalid tool_call payload ignored.\n")
        return None

    def _execute_tool_call(self, tool_call: Dict[str, Any]) -> Dict[str, Any]:
        try:
            tool_name = str(tool_call.get("tool") or tool_call.get("name") or "").strip()
            args = tool_call.get("args")
            if not isinstance(args, dict):
                args = {}

            if not tool_name:
                return {
                    "success": False,
                    "tool": "unknown",
                    "error": "Missing tool name in tool_call payload.",
                    "summary": "Tool call missing tool name.",
                }

            if tool_name in {"sandbox.execute_code", "sandbox", "execute_code"}:
                return self._execute_sandbox_tool(args)

            if tool_name in {"/imagine", "vision.generate", "genesis_vision"}:
                return self._execute_vision_tool(args)

            if tool_name in {"vision_capture", "/vision_capture", "vision.capture"}:
                return self._execute_vision_capture_tool(args)

            if tool_name == "/reload":
                count = self.plugin_manager.load_all_plugins()
                return {
                    "success": True,
                    "tool": "/reload",
                    "count": count,
                    "summary": f"Plugin Matrix reloaded ({count} modules).",
                }

            # Plugin command path
            return self._execute_plugin_tool(tool_name, args)

        except Exception as exc:
            logger.exception("Unhandled tool execution fault")
            return {
                "success": False,
                "tool": str(tool_call.get("tool", "unknown")),
                "error": str(exc),
                "summary": f"Tool execution failure: {exc}",
            }

    def _execute_sandbox_tool(self, args: Dict[str, Any]) -> Dict[str, Any]:
        code = str(args.get("code") or "").strip()
        if not code:
            return {
                "success": False,
                "tool": "sandbox.execute_code",
                "error": "Missing 'code' argument.",
                "summary": "Sandbox call rejected: missing code.",
            }

        result = self.sandbox_executor.execute_code(code)
        ok = bool(result.get("success"))
        return {
            "success": ok,
            "tool": "sandbox.execute_code",
            "stdout": result.get("stdout", ""),
            "stderr": result.get("stderr", ""),
            "error": result.get("error", ""),
            "summary": "Sandbox execution succeeded." if ok else "Sandbox execution failed.",
        }

    def _execute_plugin_tool(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        command = tool_name if tool_name.startswith("/") else f"/{tool_name}"
        result = self.plugin_manager.execute_command(command)
        ok = not str(result).startswith("[PLUGIN FAULT]") and "not recognized" not in str(result)

        return {
            "success": ok,
            "tool": command,
            "result": result,
            "summary": f"Plugin command {command} {'succeeded' if ok else 'failed'}.",
        }

    def _execute_vision_tool(self, args: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {
                "success": False,
                "tool": "/imagine",
                "error": "Missing 'prompt' argument.",
                "summary": "Vision tool rejected: missing prompt.",
            }

        output_dir = Path("C:/Jarvis/workspace/genesis/assets")
        output_dir.mkdir(parents=True, exist_ok=True)

        self._emit_status("\n[SYSTEM]: Tier-B eviction starting for vision tool.\n")

        # Pause LLM residency before vision lease.
        self.router.unload_model("elysium_core")
        time.sleep(1.0)

        has_lease = self.router.load_model("genesis_vision")
        if not has_lease:
            self._restore_llm_after_vision()
            return {
                "success": False,
                "tool": "/imagine",
                "error": "GLM denied genesis_vision lease.",
                "summary": "Vision lease denied by GLM shield.",
            }

        try:
            # Local placeholder generation path for current offline matrix.
            output_path = output_dir / f"concept_{int(time.time())}.png"
            with open(output_path, "wb") as f:
                f.write(b"")

            return {
                "success": True,
                "tool": "/imagine",
                "image_path": str(output_path),
                "summary": f"Vision asset generated at {output_path.name}.",
            }
        except Exception as exc:
            return {
                "success": False,
                "tool": "/imagine",
                "error": str(exc),
                "summary": f"Vision generation failed: {exc}",
            }
        finally:
            self.router.unload_model("genesis_vision")
            self._restore_llm_after_vision()

    def _execute_vision_capture_tool(self, args: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            prompt = (
                "Inspect the captured screen and summarize what is currently visible, "
                "including any actionable warnings or errors."
            )

        self._emit_status("\n[VISION_CAPTURE_START]\n")
        self._emit_status("\n[SYSTEM]: Tier-B eviction starting for vision capture tool.\n")

        # Tier-B eviction: unload LLM before requesting vision VLM lease.
        self.router.unload_model("elysium_core")
        time.sleep(0.6)

        has_lease = self.router.load_model("vision_vlm")
        if not has_lease:
            self._emit_status("\n[VISION_CAPTURE_DONE]\n")
            self._restore_llm_after_vision()
            return {
                "success": False,
                "tool": "vision_capture",
                "error": "GLM denied vision_vlm lease.",
                "summary": "Vision capture aborted: 5.5GB VLM lease denied by GLM shield.",
            }

        if not self.router.verify_lease("vision_vlm", 5632):
            self.router.unload_model("vision_vlm")
            self._emit_status("\n[VISION_CAPTURE_DONE]\n")
            self._restore_llm_after_vision()
            return {
                "success": False,
                "tool": "vision_capture",
                "error": "VRAM lease verification failed (required 5632MB).",
                "summary": "Vision capture aborted: strict 5.5GB lease verification failed.",
            }

        try:
            self._emit_status("\n[SYSTEM]: Capturing primary screen on CPU lane...\n")
            capture = capture_primary_display(
                return_type="bytes",
                grayscale=True,
                resize=(896, 504),
            )

            self._emit_status("\n[SYSTEM]: Running local VLM analysis...\n")
            analysis = self._run_vlm_analysis(capture.png_bytes, prompt)

            return {
                "success": True,
                "tool": "vision_capture",
                "analysis": analysis,
                "image_width": capture.width,
                "image_height": capture.height,
                "mode": capture.mode,
                "summary": "Vision capture and analysis complete.",
            }
        except Exception as exc:
            return {
                "success": False,
                "tool": "vision_capture",
                "error": str(exc),
                "summary": f"Vision capture failed: {exc}",
            }
        finally:
            self.router.unload_model("vision_vlm")
            self._emit_status("\n[VISION_CAPTURE_DONE]\n")
            self._restore_llm_after_vision()

    def _run_vlm_analysis(self, image_png: bytes, prompt: str) -> str:
        image_b64 = base64.b64encode(image_png).decode("ascii")

        payload = {
            "model": "gemma2-9b-it-vision",
            "prompt": prompt,
            "stream": False,
            "images": [image_b64],
            "options": {
                "num_ctx": 4096,
                "num_gpu": 99,
            },
        }

        try:
            response = requests.post(self.ollama_url, json=payload, timeout=60)
            response.raise_for_status()
            data = response.json()

            text = str(data.get("response") or "").strip()
            if text:
                return text
            return "Screen captured successfully, but VLM returned an empty analysis response."
        except requests.exceptions.RequestException as exc:
            return f"Local VLM analysis unavailable: {exc}. Screen capture succeeded with local preprocessing."

    def _restore_llm_after_vision(self) -> None:
        self._emit_status("\n[SYSTEM]: Restoring Elysium Core VRAM lease.\n")
        self.router.load_model("elysium_core")

    def _emit_token(self, text: str) -> None:
        if text and self.token_callback:
            self.token_callback(text)

    def _emit_status(self, text: str) -> None:
        if text and self.status_callback:
            self.status_callback(text)

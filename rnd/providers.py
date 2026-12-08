from __future__ import annotations

from dataclasses import dataclass
import json
import os
import ssl
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, Request, build_opener

from .config import ModelSpec

try:
    import certifi  # type: ignore
except ImportError:
    certifi = None


class ProviderError(RuntimeError):
    """Raised when an upstream LLM provider call fails after fallbacks."""


@dataclass(frozen=True)
class CompletionResult:
    text: str
    provider: str
    model_used: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    reported_usd: float | None
    latency_ms: int
    fallback_used: bool = False


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if certifi is not None:
        ctx.load_verify_locations(cafile=certifi.where())
    return ctx


def _http_json(
    url: str,
    api_key: str,
    payload: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "GameCode-RnD/0.1",
    }
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    opener = build_opener(HTTPSHandler(context=_ssl_context()))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(4_000_000).decode("utf-8", errors="replace")
            return json.loads(raw)
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read(1024).decode("utf-8", errors="replace")
        except Exception:
            pass
        raise ProviderError(f"HTTP {exc.code} from {url}: {body[:240]}") from None
    except (URLError, TimeoutError, ValueError, OSError) as exc:
        raise ProviderError(f"Network/parse error calling {url}: {exc}") from None


class LiveProviderRouter:
    """Unified router across Google AI Studio (OpenAI-compat) and OpenRouter."""

    def __init__(self, providers_cfg: dict[str, Any]) -> None:
        self.providers_cfg = providers_cfg

    def _api_key(self, provider: str) -> str:
        env_name = self.providers_cfg[provider]["env_key"]
        key = os.environ.get(env_name, "").strip()
        if not key:
            raise ProviderError(f"Missing API key in environment variable '{env_name}' for provider '{provider}'.")
        return key

    def complete(
        self,
        spec: ModelSpec,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float = 0.2,
        json_mode: bool = False,
        timeout: int = 60,
    ) -> CompletionResult:
        if spec.provider == "openrouter":
            return self._call_openrouter(spec, system, user, max_tokens, temperature, json_mode, timeout)
        if spec.provider == "google":
            return self._call_google(spec, system, user, max_tokens, temperature, json_mode, timeout)
        raise ProviderError(f"Unsupported live provider '{spec.provider}' in R&D harness.")

    def _call_openrouter(
        self,
        spec: ModelSpec,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float,
        json_mode: bool,
        timeout: int,
    ) -> CompletionResult:
        cfg = self.providers_cfg["openrouter"]
        api_key = self._api_key("openrouter")
        url = f"{cfg['base_url'].rstrip('/')}/chat/completions"
        # OpenRouter enforces max 3 models in the fallback array
        candidate_models = [spec.model, *spec.fallbacks][:3]
        payload: dict[str, Any] = {
            "model": candidate_models[0],
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if len(candidate_models) > 1:
            payload["models"] = candidate_models
        if json_mode and not spec.model.endswith(":free") and spec.model != "openrouter/free":
            payload["response_format"] = {"type": "json_object"}
        # Prevent OpenRouter free reasoning models from burning 100% of max_tokens in hidden CoT
        if spec.model.endswith(":free") or spec.model == "openrouter/free":
            payload["reasoning"] = {"effort": "minimal", "exclude": True}
        if spec.is_paid and cfg.get("zdr_enforce_for_paid", True):
            payload["provider"] = {"data_collection": "deny"}

        headers = {
            "HTTP-Referer": "https://gamecode.local/rnd",
            "X-Title": "GameCode Multi-LLM R&D",
        }
        start = time.perf_counter()
        or_timeout = min(35, timeout)
        try:
            resp = _http_json(url, api_key, payload=payload, extra_headers=headers, timeout=or_timeout)
        except ProviderError:
            if "reasoning" in payload or "response_format" in payload:
                payload.pop("reasoning", None)
                payload.pop("response_format", None)
                resp = _http_json(url, api_key, payload=payload, extra_headers=headers, timeout=or_timeout)
            else:
                raise
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return self._parse_openai_response("openrouter", spec.model, resp, elapsed_ms)

    def _call_google(
        self,
        spec: ModelSpec,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float,
        json_mode: bool,
        timeout: int,
    ) -> CompletionResult:
        cfg = self.providers_cfg["google"]
        api_key = self._api_key("google")
        url = f"{cfg['base_url'].rstrip('/')}/chat/completions"
        candidates = [spec.model, *spec.fallbacks]
        last_error: Exception | None = None
        for idx, model_name in enumerate(candidates):
            payload: dict[str, Any] = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
            if "gemini-4" in model_name:
                payload["reasoning_effort"] = "low"
            start = time.perf_counter()
            try:
                resp = _http_json(url, api_key, payload=payload, timeout=min(35, timeout))
                elapsed_ms = int((time.perf_counter() - start) * 1000)
                parsed = self._parse_openai_response(
                    "google", spec.model, resp, elapsed_ms, fallback_used=(idx > 0), default_model=model_name
                )
                if not parsed.text.strip():
                    raise ProviderError(f"Empty content returned by {model_name} (reasoning exhausted max_tokens).")
                return parsed
            except ProviderError as exc:
                last_error = exc
                # Brief backoff on 429 burst RPM before trying next fallback candidate
                if "HTTP 429" in str(exc):
                    time.sleep(2.0)
                continue
        raise ProviderError(f"All Google AI Studio candidates failed ({candidates}): {last_error}")

    @staticmethod
    def _parse_openai_response(
        provider: str,
        requested_model: str,
        resp: dict[str, Any],
        elapsed_ms: int,
        fallback_used: bool = False,
        default_model: str | None = None,
    ) -> CompletionResult:
        try:
            choice = resp["choices"][0]
            content = choice["message"]["content"]
            if not isinstance(content, str):
                content = json.dumps(content)
        except (KeyError, IndexError, TypeError):
            raise ProviderError(f"Unexpected response shape from {provider}: {str(resp)[:240]}") from None

        usage = resp.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        prompt_details = usage.get("prompt_tokens_details") or {}
        cached_tokens = int(prompt_details.get("cached_tokens") or 0)
        reported_cost = usage.get("cost")
        reported_usd = float(reported_cost) if isinstance(reported_cost, (int, float)) else None
        model_used = str(resp.get("model") or default_model or requested_model)
        used_fb = fallback_used or (model_used != requested_model and requested_model != "openrouter/free")
        return CompletionResult(
            text=content,
            provider=provider,
            model_used=model_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
            reported_usd=reported_usd,
            latency_ms=elapsed_ms,
            fallback_used=used_fb,
        )

    def discover(self) -> dict[str, Any]:
        """Inspect live available models and key metadata for configured providers."""
        report: dict[str, Any] = {}
        # OpenRouter discovery
        or_key = os.environ.get(self.providers_cfg["openrouter"]["env_key"], "").strip()
        if or_key:
            base = self.providers_cfg["openrouter"]["base_url"].rstrip("/")
            key_info = _http_json(f"{base}/key", or_key, timeout=20)
            models_resp = _http_json(f"{base}/models", or_key, timeout=25)
            free_ids = [
                m["id"]
                for m in models_resp.get("data", [])
                if isinstance(m, dict)
                and isinstance(m.get("id"), str)
                and (m["id"].endswith(":free") or m["id"] == "openrouter/free")
            ]
            report["openrouter"] = {
                "connected": True,
                "key_data": key_info.get("data", {}),
                "free_model_count": len(free_ids),
                "sample_free_models": sorted(free_ids)[:25],
            }
        else:
            report["openrouter"] = {"connected": False, "reason": "OPENROUTER_API_KEY not set"}

        # Google AI Studio discovery
        g_key = os.environ.get(self.providers_cfg["google"]["env_key"], "").strip()
        if g_key:
            base = self.providers_cfg["google"]["base_url"].rstrip("/")
            models_resp = _http_json(f"{base}/models", g_key, timeout=20)
            ids = [
                m["id"]
                for m in models_resp.get("data", [])
                if isinstance(m, dict) and isinstance(m.get("id"), str)
            ]
            report["google"] = {
                "connected": True,
                "model_count": len(ids),
                "models": sorted(ids)[:30],
            }
        else:
            report["google"] = {"connected": False, "reason": "GEMINI_API_KEY not set"}
        return report


class MockProviderRouter:
    """Deterministic offline provider for unit tests and zero-cost dry-run benchmarks."""

    def complete(
        self,
        spec: ModelSpec,
        system: str,
        user: str,
        max_tokens: int,
        temperature: float = 0.2,
        json_mode: bool = False,
        timeout: int = 60,
    ) -> CompletionResult:
        prompt_tokens = max(60, (len(system) + len(user)) // 4)
        lower_sys = system.lower()
        lower_user = user.lower()

        if "structured reviewer" in lower_sys:
            # Simulate realistic cross-family review: escalate Unreal/complex or simulated defect cases
            if "uproperty" in lower_user and "raw pointer" in lower_user and "revision 1" not in lower_user:
                body = json.dumps({
                    "verdict": "FAIL",
                    "confidence": 0.91,
                    "defects": [
                        {
                            "severity": "BLOCKER",
                            "location": "AActor header",
                            "issue": "Raw UObject pointer lacks UPROPERTY() and risks GC dangling pointer.",
                            "fix": "Wrap member in UPROPERTY() or use TObjectPtr<T> / TWeakObjectPtr<T>.",
                        }
                    ],
                })
            elif "ambiguous" in lower_user or "replicated" in lower_user:
                body = json.dumps({
                    "verdict": "WARN",
                    "confidence": 0.72,
                    "defects": [
                        {
                            "severity": "BLOCKER",
                            "location": "GetLifetimeReplicatedProps",
                            "issue": "Verify server authority and DOREPLIFETIME condition.",
                            "fix": "Ensure HasAuthority() guard and DOREPLIFETIME registration.",
                        }
                    ],
                })
            else:
                body = json.dumps({"verdict": "PASS", "confidence": 0.93, "defects": []})
        elif "architectural micro-blueprint" in lower_sys:
            body = json.dumps({
                "blueprint": [
                    "Define clean interface + ScriptableObject/DataAsset boundary",
                    "Zero heap allocations in Tick/Update hot path",
                    "Keep serialization deterministic with explicit schema version",
                ],
                "invariants": ["No circular dependencies", "Strict null/lifetime guards"],
                "risk_level": "medium",
            })
        elif "monitoring arbiter" in lower_sys:
            needs_patch = '"verdict": "warn"' in lower_user or '"verdict": "fail"' in lower_user
            if not needs_patch:
                body = json.dumps({
                    "decision": "APPROVE",
                    "summary": "Verified invariants; no patch needed.",
                    "patched_code": "",
                })
            else:
                body = json.dumps({
                    "decision": "APPROVE_WITH_PATCH",
                    "summary": "Verified GC/authority invariants and applied minimal fix.",
                    "patched_code": (
                        "```cpp\n"
                        "#pragma once\n"
                        "#include \"CoreMinimal.h\"\n"
                        "#include \"GameFramework/Actor.h\"\n"
                        "UCLASS()\n"
                        "class AReplicatedHealthActor : public AActor {\n"
                        "    GENERATED_BODY()\n"
                        "public:\n"
                        "    UPROPERTY(ReplicatedUsing=OnRep_Health)\n"
                        "    float Health = 100.0f;\n"
                        "    UFUNCTION()\n"
                        "    void OnRep_Health() {}\n"
                        "};\n"
                        "```"
                    ),
                })
        elif "session digest compressor" in lower_sys:
            body = json.dumps({
                "decisions": ["Maintained zero-alloc Unity/Unreal pattern"],
                "files": [],
                "constraints": ["C++ and C# only"],
            })
        else:
            # Inspect the actual task field rather than session constraints
            try:
                task_text = str(json.loads(user).get("task", user)).lower()
            except ValueError:
                task_text = lower_user
            if "unreal" in task_text or "c++" in task_text or "uproperty" in task_text:
                code = (
                    "```cpp\n"
                    "#pragma once\n"
                    "#include \"CoreMinimal.h\"\n"
                    "#include \"GameFramework/Actor.h\"\n"
                    "UCLASS()\n"
                    "class AGameActor : public AActor {\n"
                    "    GENERATED_BODY()\n"
                    "public:\n"
                    "    UPROPERTY(VisibleAnywhere)\n"
                    "    TObjectPtr<USceneComponent> Root;\n"
                    "    virtual void Tick(float DeltaTime) override { Super::Tick(DeltaTime); }\n"
                    "};\n"
                    "```"
                )
            elif "documentation" in task_text or "markdown" in task_text or "readme" in task_text:
                code = "# Integration Guide\n\n1. Attach the component.\n2. Run unit verification."
            else:
                code = (
                    "```csharp\n"
                    "using UnityEngine;\n"
                    "public sealed class HealthComponent : MonoBehaviour {\n"
                    "    [SerializeField] private float maxHealth = 100f;\n"
                    "    private float _currentHealth;\n"
                    "    private void Awake() { _currentHealth = maxHealth; }\n"
                    "    public void ApplyDamage(float amount) { _currentHealth = Mathf.Max(0f, _currentHealth - amount); }\n"
                    "}\n"
                    "```"
                )
            body = json.dumps({
                "answer": f"Implemented requested solution.\n\n{code}",
                "risk_flags": ["replicated"] if "replicated" in task_text else [],
            })

        completion_tokens = min(max_tokens, max(30, len(body) // 4))
        return CompletionResult(
            text=body,
            provider=spec.provider,
            model_used=spec.model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=int(prompt_tokens * 0.4) if spec.is_paid else 0,
            reported_usd=None,
            latency_ms=45 if not spec.is_paid else 85,
            fallback_used=False,
        )

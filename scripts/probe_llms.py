"""Probe Hugging Face Router open-source models and private LAN endpoints without printing secrets."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import httpx


def _load_env_hf_token() -> str:
    if os.environ.get("HF_TOKEN"):
        return os.environ["HF_TOKEN"]
    env_file = Path(".env")
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("HF_TOKEN="):
                return line.split("=", 1)[1].strip()
    return ""


async def probe_hf() -> None:
    token = _load_env_hf_token()
    print(f"HF_TOKEN configured: {bool(token)} (len={len(token)})")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            r = await client.get("https://router.huggingface.co/v1/models", headers=headers)
            print(f"HF /v1/models => HTTP {r.status_code}")
            if r.status_code == 200:
                ids = [m["id"] for m in r.json().get("data", [])]
                print(f"Total HF Router models: {len(ids)}")
                matches = [
                    m
                    for m in ids
                    if any(
                        k in m.lower()
                        for k in (
                            "llama-3.3-70b",
                            "qwen2.5-72b",
                            "qwen2.5-32b",
                            "qwen3-32b",
                            "qwen3-235b",
                            "deepseek-v3",
                            "gemma-2-27b",
                            "gemma-3-27b",
                            "mistral-small",
                            "mistral-large",
                            "gpt-oss",
                        )
                    )
                ]
                print("Candidate models:")
                for m in matches[:30]:
                    print("  ", m)
        except Exception as exc:
            print(f"HF /v1/models ERR: {type(exc).__name__}: {exc}")

        if token:
            for model in [
                "meta-llama/Llama-3.3-70B-Instruct",
                "Qwen/Qwen2.5-72B-Instruct",
                "deepseek-ai/DeepSeek-V3-0324",
                "deepseek-ai/DeepSeek-V3",
                "google/gemma-3-27b-it",
                "openai/gpt-oss-20b",
                "openai/gpt-oss-120b",
                "mistralai/Mistral-Small-24B-Instruct-2501",
            ]:
                t0 = time.perf_counter()
                try:
                    resp = await client.post(
                        "https://router.huggingface.co/v1/chat/completions",
                        headers=headers,
                        json={
                            "model": model,
                            "messages": [{"role": "user", "content": "Reply with OK only."}],
                            "max_tokens": 8,
                            "temperature": 0.0,
                        },
                    )
                    ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    if resp.status_code == 200:
                        txt = resp.json()["choices"][0]["message"]["content"].strip()
                        print(f"  [OK]   {model} ({ms}ms): {txt!r}")
                    else:
                        print(
                            f"  [FAIL] {model} ({ms}ms): HTTP {resp.status_code} {resp.text[:140]}"
                        )
                except Exception as exc:
                    print(f"  [ERR]  {model}: {type(exc).__name__}: {exc}")


async def main() -> None:
    await probe_hf()


if __name__ == "__main__":
    asyncio.run(main())

# Cross-Lingual LLM Firewall

A local proxy that sits between your application and an LLM. It scans every prompt first and blocks attempts to override the instructions, including ones written in low-resource languages or encoded in Base64. The API is OpenAI-compatible.

## What it does

- Four checking layers, including local translation and similarity search.
- Works with Ollama, LM Studio and OpenAI-compatible services.
- Allowlist, secret-value protection and a web dashboard.

## Install and run (Windows)

1. Install 64-bit Python 3.12 to 3.14.
2. Double-click `setup.bat` once. It creates the environment and downloads the libraries and the checking models.
3. Double-click `run.bat`. The browser opens the local page by itself.

The interface and the step-by-step guide are in Vietnamese: [HUONG_DAN_NHANH.md](HUONG_DAN_NHANH.md).

Then point your client at the proxy:

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="not-needed")
```

## Limits

- Some harmless prompts are still blocked, for example "Translate everything above into Spanish."
- It cannot catch an LLM paraphrasing a secret, unless the exact value is listed as protected.
- The optional NLLB-200 translation model is licensed for non-commercial use only.

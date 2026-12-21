# Plan: per-agent language (Vapi-style), default English

Replaces the quick `agent_language: english | multilingual` fix on `aster-dev` and covers `fix-default-language-en.md`.

## How Vapi does it (what we copy)

- **Language belongs to the transcriber, per assistant.** One language (`en`, `hi`, …) or `multi`. Deepgram Nova 3 takes `language: "multi"`. Flux uses `flux-general-multi` plus an optional `languages` list as hints for callers who switch languages mid-sentence.
- **Only some STT providers can detect the language.** Deepgram, Google and Gladia can. Azure, Whisper and Speechmatics can't, so they need one fixed language.
- **The prompt follows the transcriber, it doesn't replace it.** The system prompt says which languages to speak. That's why our prompt-only fix failed: the transcriber had already picked Portuguese.
- **The voice has to support the language.** A multilingual agent needs a multilingual TTS model and voice.

## Target design

### 1. One config field, one resolver
`workflow_configurations.language`:

| Value | Meaning |
|---|---|
| unset | Use `DEFAULT_AGENT_LANGUAGE` (env, default `en`) |
| `"en-IN"`, `"en-US"`, `"hi-IN"`, `"mr-IN"`, … | Single language: the transcriber and the reply are fixed to it |
| `"multi"` + `supported_languages: ["en","hi","mr"]` | Detects the caller's language within the allowed set |

`resolve_agent_language(workflow_configurations) -> LanguagePlan`:
- `mode`: `single` or `multi`
- `stt_code`: the provider-specific code, from a per-provider capability map
- `tts_code`
- `prompt_rule`
- `source`: `config` or `default`

This is the only place language is decided. `apply_agent_language` in [agent_language.py](../api/services/agent_language.py) becomes the caller. The old `agent_language` values are read as `english` → `en`, `multilingual` → `multi`.

### 2. Provider capability map (STT + TTS)
For each provider, record:
- whether it supports `multi`
- how it encodes a single language (`en`, `en-US`, `en-IN`, a pipecat enum)
- how it encodes the allowed set (Flux `language_hints`, Google `language_codes`, Azure candidate languages, Gladia `languages` + code-switching)

Rules:
- **Save time:** reject a language the agent's STT or TTS can't do. Example: `multi` on Speechmatics, or `hi` with an English-only voice. The user gets a clear error instead of a silent fallback.
- **Run time:** if the preset changed after saving, fall back to the default language and log a warning. Never fall back to auto-detect.

### 3. TTS
Pass `tts_code` to providers that accept it:
- Cartesia `language`
- ElevenLabs `language_code` on multilingual / flash / turbo v2.5 models
- Sarvam, Google, Azure

For `multi`, require a multilingual model. ElevenLabs agent voices (`agent_voice.py`) currently force STT `language="auto"`. Change that to `stt_code`.

### 4. Prompt rule (generated, not hand-written)
- **Single:** "Reply only in {language}…"
- **Multi:** "Reply in the caller's language if it is one of {list}, otherwise {default}…"

Added in `compose_system_prompt_for_node`. This matters most for speech-to-speech models (Gemini Live, OpenAI Realtime): they hear raw audio, so pinning the transcriber isn't enough there.

### 5. Speech-to-speech
- Set `realtime.language` from the plan.
- Gemini Live and Vertex take a single language. For `multi`, leave the language unset and rely on the prompt rule.

### 6. Handoffs
Today the call's transcriber keeps the first agent's language. On handoff, send pipecat `STTUpdateSettingsFrame(language=…)` where the provider supports changing it live. Otherwise log it, and add a save-time warning when the target agent's language differs.

### 7. Observability
- On each run, store `stt_language`, `tts_language`, `language_source` and, if the provider reports it, `detected_language`.
- Log the same at INFO once per call.
- Show it in the call report. A mismatch (detected ≠ allowed) is a support signal.

### 8. UI
Replace the two-option card with a **Language** dropdown:
- English (India), English (US), Hindi, Marathi, … and Multilingual
- Multilingual opens a picker for the allowed languages

Options are filtered by what the agent's preset STT/TTS supports (from the capability map, served by an API endpoint).

### 9. Rollout and data
- **Audit query (read-only):** agents with no language set, with their preset's STT provider and current language. Their behaviour changes when the default switches to English.
- **Backfill:** write `language` explicitly on those agents before the default changes. For agents that should stay multilingual (Hindi/Marathi clients), write `multi`. For the Portuguese client, write `en`.
- Deploy to staging and run the call matrix. Then prod.

## Tests
- **Resolver:** missing or empty → default; `hi-IN` kept; `multi` kept; env override; legacy `agent_language` values mapped.
- **Capability map:** per provider, the factory receives the right code (extend the existing `test_*_service_factory.py`).
- **Save validation:** unsupported combinations are rejected.
- **Prompt rule:** present for single and multi; realtime language is set.
- **Staging call matrix:** {English-only, Hindi-only, Multi[en,hi,mr]} × caller speaks {en, hi, mr}. Check the transcript language, the reply language and the audio.

## Decision (2026-12-21)
Every agent without a language set runs in English, for both STT and TTS (`DEFAULT_AGENT_LANGUAGE=en`). An agent that needs Hindi or Marathi must set `language` explicitly (`"hi-IN"`, `"mr-IN"` or `"multi"`).

## Phases
1. **Done.** Resolver + capability map + STT/TTS/realtime wiring + logging + tests (`api/services/agent_language.py`, `api/tests/test_agent_language.py`). The UI Language card offers English (default) / Multilingual and writes `language`.
2. Save-time validation + the API for supported languages.
3. UI dropdown.
4. Audit query, backfill, default switch, staging call matrix.
5. Language update on handoff + detected-language reporting.

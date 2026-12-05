"""
app.py — CyberSense Streamlit Chat UI with Voice Input + Multilingual STT.
"""

from __future__ import annotations

import json
from typing import Generator

import httpx
import streamlit as st

# Voice input — browser-based, zero server load
from cybersense.ui.voice_input import (
    DEFAULT_LANGUAGE_CODE,
    render_voice_input,
    voice_language_selector,
)

# Optional translation (non-English ↔ English before/after RAG query)
try:
    from deep_translator import GoogleTranslator as _GoogleTranslator
    TRANSLATION_AVAILABLE = True
except Exception:
    _GoogleTranslator = None  # type: ignore[assignment,misc]
    TRANSLATION_AVAILABLE = False

try:
    from langdetect import detect as _detect_lang
except Exception:
    _detect_lang = None  # type: ignore[assignment]


# ── Config ──────────────────────────────────────────────────────────────────────

API_BASE = st.secrets.get("API_BASE_URL", "https://cybersense-api-vorj.onrender.com")
CHAT_ENDPOINT = f"{API_BASE}/api/v1/chat"
UPLOAD_ENDPOINT = f"{API_BASE}/api/v1/documents"


# ── Page config ─────────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="CyberSense",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ── Session state ────────────────────────────────────────────────────────────────

for _k, _v in {
    "messages": [],
    "conversation_id": None,
    "voice_transcript": "",
    "voice_lang": DEFAULT_LANGUAGE_CODE,
}.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v


# ── Sidebar ──────────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("## 🛡️ CyberSense")
    st.caption("AI-powered cybersecurity knowledge assistant")
    st.divider()

    # Data source toggles
    st.markdown("**📚 Data Sources**")
    enabled_sources: list[str] = []
    if st.checkbox("MITRE ATT&CK",  value=True): enabled_sources.append("attack")
    if st.checkbox("MITRE CWE",      value=True): enabled_sources.append("cwe")
    if st.checkbox("OWASP Top 10",   value=True): enabled_sources.append("owasp")
    if st.checkbox("Custom Docs",    value=True): enabled_sources.append("upload")

    st.divider()

    # Voice language selector
    st.markdown("**🎙️ Voice Input**")
    selected_lang = voice_language_selector(label="Speak in", key="sidebar_voice_lang")
    st.session_state.voice_lang = selected_lang

    if selected_lang != "en-US":
        if TRANSLATION_AVAILABLE:
            st.info(
                "🌐 Non-English voice input will be **auto-translated to English** before querying.",
                icon="ℹ️",
            )
        else:
            st.warning(
                "Install `deep-translator>=1.11.4` for auto-translation of non-English speech.",
                icon="⚠️",
            )

    st.divider()

    # Controls
    st.markdown("**⚙️ Controls**")
    if st.button("🗑️ Clear conversation", use_container_width=True):
        st.session_state.messages = []
        st.session_state.conversation_id = None
        st.session_state.voice_transcript = ""
        st.rerun()

    # Health check
    st.divider()
    st.markdown("**📄 Upload Documents**")
    uploaded_files = st.file_uploader(
        "Drag & drop files to index into Qdrant",
        type=["pdf", "docx", "md", "txt", "html"],
        accept_multiple_files=True,
        key="sidebar_file_uploader",
        help="Supported: PDF, DOCX, MD, TXT, HTML (max 25 MB each)",
    )
    if uploaded_files and st.button("📤 Upload & Index", use_container_width=True):
        for uf in uploaded_files:
            with st.spinner(f"Indexing {uf.name}..."):
                try:
                    resp = httpx.post(
                        UPLOAD_ENDPOINT,
                        files={"file": (uf.name, uf.getvalue(), uf.type or "application/octet-stream")},
                        timeout=90,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        st.success(
                            f"✅ {uf.name} indexed (added: {data.get('added', 0)}, updated: {data.get('updated', 0)})"
                        )
                    else:
                        st.error(f"❌ {uf.name}: HTTP {resp.status_code} — {resp.text}")
                except Exception as exc:
                    st.error(f"❌ {uf.name}: Upload failed — {exc}")

    st.divider()
    st.markdown("**🔌 API Status**")
    if st.button("Check health", use_container_width=True):
        try:
            r = httpx.get(f"{API_BASE}/health", timeout=35)
            st.success("API: Online ✅") if r.status_code == 200 else st.error(f"API: HTTP {r.status_code}")
        except Exception as e:
            st.error(f"API: Unreachable — {e}")


# ── Helpers ──────────────────────────────────────────────────────────────────────

def _translate_long(text: str, src: str, dest: str) -> str:
    """Translate *text* from *src* to *dest*, splitting paragraphs if > 4000 chars."""
    if _GoogleTranslator is None or not text.strip():
        return text
    if len(text) <= 4000:
        return _GoogleTranslator(source=src, target=dest).translate(text) or text
    parts: list[str] = []
    for para in text.split("\n\n"):
        if para.strip():
            parts.append(_GoogleTranslator(source=src, target=dest).translate(para) or para)
        else:
            parts.append("")
    return "\n\n".join(parts)


def _resolve_query_lang(text: str, selected_voice_lang: str) -> str:
    """Return 2-letter language code for the query ('en' if English)."""
    if not selected_voice_lang.startswith("en"):
        return selected_voice_lang.split("-")[0]
    if _detect_lang is not None and len(text.strip()) >= 4:
        try:
            detected = _detect_lang(text)
            if detected and not detected.startswith("en"):
                return detected
        except Exception:
            pass
    return "en"


def maybe_translate_query(text: str, selected_voice_lang: str) -> tuple[str, str | None, str]:
    """
    Translate query to English if needed.
    Returns (english_query, original_or_None, target_response_lang).
    """
    src_lang = _resolve_query_lang(text, selected_voice_lang)
    if src_lang == "en" or not TRANSLATION_AVAILABLE or _GoogleTranslator is None:
        return text, None, "en"
    try:
        translated = _translate_long(text, src=src_lang, dest="en")
        if translated and translated.lower() != text.lower():
            return translated, text, src_lang
        return text, None, src_lang
    except Exception as exc:
        st.warning(f"⚠️ Auto-translation failed ({exc}); sending original text.", icon="⚠️")
        return text, None, "en"


def maybe_translate_response(text: str, target_lang: str) -> str:
    """Translate English response back to *target_lang* before displaying."""
    if target_lang == "en" or not TRANSLATION_AVAILABLE or _GoogleTranslator is None or not text.strip():
        return text
    try:
        return _translate_long(text, src="en", dest=target_lang)
    except Exception as exc:
        st.warning(f"⚠️ Could not translate response to '{target_lang}' ({exc}); showing English.", icon="⚠️")
        return text


def stream_chat(
    query: str,
    conv_id: str | None,
    sources: list[str],
) -> Generator[str, None, None]:
    """Stream a chat response from the CyberSense API via SSE."""
    payload: dict = {
        "message": query,
        "session_id": conv_id,
        "stream": True,
    }
    # Only filter when user narrows sources; when all 4 are checked, search full Qdrant corpus
    if sources and len(sources) < 4:
        payload["filters"] = {"sources": sources}
    with httpx.stream(
        "POST",
        CHAT_ENDPOINT,
        json=payload,
        headers={"Accept": "text/event-stream"},
        timeout=90,
    ) as resp:
        # Read error body before raise_for_status so .text is available
        if resp.status_code >= 400:
            resp.read()
        resp.raise_for_status()
        for line in resp.iter_lines():
            if line.startswith("data: "):
                data = line[6:]
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                    # Token stream: {"token": "..."}
                    if "token" in chunk:
                        yield chunk["token"]
                    # Final summary frame: {"done": true, "session_id": "...", ...}
                    if chunk.get("done") and "session_id" in chunk:
                        st.session_state.conversation_id = chunk["session_id"]
                except json.JSONDecodeError:
                    yield data


# ── Main UI ──────────────────────────────────────────────────────────────────────

st.markdown("## 🛡️ CyberSense — Cybersecurity AI Assistant")
st.caption(
    "Ask anything about MITRE ATT&CK techniques, CWE weaknesses, OWASP risks, "
    "or upload your own security documents."
)

# Chat history container (new messages also render inside here so the voice button stays below)
chat_container = st.container()
with chat_container:
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

# ── Voice input row ───────────────────────────────────────────────────────────────

voice_col, info_col = st.columns([2, 4], gap="small")

with voice_col:
    voice_result = render_voice_input(
        lang=st.session_state.voice_lang,
        key="main_voice_btn",
    )
    if voice_result:
        st.session_state.voice_transcript = voice_result

with info_col:
    if st.session_state.voice_transcript:
        st.info(f'🎙️ Heard: **"{st.session_state.voice_transcript}"**')

# ── Chat input ────────────────────────────────────────────────────────────────────

user_input = st.chat_input("Ask a cybersecurity question (or use voice above)…")

# Prefer typed input; fall back to voice transcript
query_raw = user_input or st.session_state.voice_transcript

if query_raw and query_raw.strip():
    st.session_state.voice_transcript = ""  # clear after use

    translated, original, target_lang = maybe_translate_query(
        query_raw.strip(), st.session_state.voice_lang
    )

    display_text = (
        f"{original}\n\n*(Auto-translated: {translated})*" if original else query_raw.strip()
    )

    # Append + display user message and assistant response inside chat_container
    # so the voice record button stays positioned below the latest AI response.
    st.session_state.messages.append({"role": "user", "content": display_text})
    with chat_container:
        with st.chat_message("user"):
            st.markdown(display_text)

        with st.chat_message("assistant"):
            placeholder = st.empty()
            full_response = ""
            try:
                if target_lang != "en":
                    with st.spinner("🌐 Generating & translating response..."):
                        for chunk in stream_chat(
                            translated, st.session_state.conversation_id, enabled_sources
                        ):
                            full_response += chunk
                        full_response = maybe_translate_response(full_response, target_lang)
                    placeholder.markdown(full_response)
                else:
                    for chunk in stream_chat(
                        translated, st.session_state.conversation_id, enabled_sources
                    ):
                        full_response += chunk
                        placeholder.markdown(full_response + "▌")
                    placeholder.markdown(full_response)
            except httpx.HTTPStatusError as e:
                try:
                    detail = e.response.text
                except Exception:
                    detail = str(e)
                full_response = f"❌ API error ({e.response.status_code}): {detail}"
                placeholder.error(full_response)
            except Exception as e:
                full_response = f"❌ Connection error: {e}"
                placeholder.error(full_response)

    st.session_state.messages.append({"role": "assistant", "content": full_response})
    # Do NOT call st.rerun() here — rerunning mid-lifecycle causes st.audio_input
    # to show "An error has occurred" after recording.

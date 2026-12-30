"""drivesafe. — Policy workspace (Modern Monochrome Editorial Streamlit UI)."""

from __future__ import annotations

import base64
import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import streamlit as st
from dotenv import load_dotenv

from src.chatbot import DriveSafeChatbot
from src.document_loader import (
    compute_sha256,
    ingest_uploaded_pdf,
    load_policy_documents,
)
from src.memory import ConversationMemory
from src.prompts import UNSUPPORTED_FALLBACK_REPLY
from src.retrieval import PolicyRetriever
from src.schemas import ChatbotResponse, DocumentRecord, PolicyChunk

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DOCUMENTS_DIR = BASE_DIR / "documents"

# ---------------------------------------------------------------------------
# Crisp Monochrome Outline Icons (CSS base64 SVG masks/images — immune to DOMPurify)
# ---------------------------------------------------------------------------
def _svg_data_uri(svg_markup: str) -> str:
    encoded = base64.b64encode(svg_markup.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


_RAW_SVGS: dict[str, str] = {
    "shield-check": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#171717" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 2.5L4.5 5.8v5.9c0 4.9 3.2 8.9 7.5 10.3 4.3-1.4 7.5-5.4 7.5-10.3V5.8L12 2.5z"/>'
        '<path d="M9 12.1l2 2 4-4"/></svg>'
    ),
    "shield": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#171717" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M12 2.5L4.5 5.8v5.9c0 4.9 3.2 8.9 7.5 10.3 4.3-1.4 7.5-5.4 7.5-10.3V5.8L12 2.5z"/></svg>'
    ),
    "calculator": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#171717" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="4" y="2" width="16" height="20" rx="2"/>'
        '<line x1="8" y1="6" x2="16" y2="6"/>'
        '<line x1="8" y1="11" x2="10" y2="11"/><line x1="14" y1="11" x2="16" y2="11"/>'
        '<line x1="8" y1="15" x2="10" y2="15"/><line x1="14" y1="15" x2="16" y2="15"/></svg>'
    ),
    "wallet": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#171717" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M20 7H5a2 2 0 0 1 0-4h13a1 1 0 0 1 1 1v3"/>'
        '<path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1V8a1 1 0 0 0-1-1H5"/>'
        '<circle cx="17" cy="14" r="1"/></svg>'
    ),
    "layers": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#171717" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        '<polygon points="12 2 2 7 12 12 22 7 12 2"/>'
        '<polyline points="2 12 12 17 22 12"/>'
        '<polyline points="2 17 12 22 22 17"/></svg>'
    ),
    "file": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#525252" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/></svg>'
    ),
    "check": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#2F6F4E" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">'
        '<polyline points="20 6 9 17 4 12"/></svg>'
    ),
    "ban": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#9B3A3A" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="9"/><line x1="5.8" y1="5.8" x2="18.2" y2="18.2"/></svg>'
    ),
    "info": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#8A611C" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/>'
        '<line x1="12" y1="16" x2="12.01" y2="16"/></svg>'
    ),
    "alert": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#9B3A3A" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>'
        '<line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>'
    ),
}

ICON_CSS_RULES = "\n".join(
    f".ds-ico-{name} {{ background-image: url(\"{_svg_data_uri(svg)}\"); }}"
    for name, svg in _RAW_SVGS.items()
)

def _ico(name: str, size: int = 16) -> str:
    return f'<span class="ds-ico ds-ico-{name}" style="width:{size}px;height:{size}px;" aria-hidden="true"></span>'


SUGGESTED_CARDS: list[dict[str, str]] = [
    {
        "key": "deductibles",
        "icon_name": "calculator",
        "category": "Deductibles",
        "subtitle": "Calculate my deductible",
        "question": "Hi, I have a 1600cc car. What will my compulsory deductible be?",
    },
    {
        "key": "coverage",
        "icon_name": "shield",
        "category": "Coverage",
        "subtitle": "What's covered?",
        "question": "Does Drive-Safe Essential cover accidental collision damage?",
    },
    {
        "key": "premiums",
        "icon_name": "wallet",
        "category": "Premiums",
        "subtitle": "Explore available discounts",
        "question": "Is there an option to reduce my annual premium?",
    },
    {
        "key": "addons",
        "icon_name": "layers",
        "category": "Add-ons",
        "subtitle": "Discover additional benefits",
        "question": "Can I add Zero Depreciation to the Essential plan instead?",
    },
]

# ---------------------------------------------------------------------------
# Page Config & Scoped CSS (Black #171717 / Ivory #FAF9F6 / Beige #DED2C0)
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="drivesafe. — Policy workspace",
    page_icon="S",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

:root {
    --ds-charcoal: #171717;
    --ds-bg: #FAF9F6;
    --ds-card: #FFFFFF;
    --ds-sidebar: #EFEEE9;
    --ds-beige: #DED2C0;
    --ds-grey: #EAE9E5;
    --ds-muted: #737373;
    --ds-border: #E0DED9;
    --ds-border-hover: #C8C4BC;
    /* Semantic status colors (small functional indicators only) */
    --ds-sem-ok: #2F6F4E;
    --ds-sem-warn: #8A611C;
    --ds-sem-err: #9B3A3A;
}

/* Base typography & surfaces */
html, body, .stApp {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    color: var(--ds-charcoal);
}

.stApp {
    background-color: var(--ds-bg);
    background-image:
        radial-gradient(ellipse 68% 42% at 50% 0%, rgba(222, 210, 192, 0.24), transparent 72%),
        radial-gradient(circle at 88% 82%, rgba(234, 233, 229, 0.45), transparent 55%);
}

/* Keep Streamlit toolbar transparent without blurring scrolled or top content */
header[data-testid="stHeader"] {
    background: transparent !important;
    backdrop-filter: none !important;
    -webkit-backdrop-filter: none !important;
    box-shadow: none !important;
}
#MainMenu, footer {
    visibility: hidden;
}

/* CSS background-image SVG icon helper (never stripped by DOMPurify) */
.ds-ico {
    display: inline-block;
    background-repeat: no-repeat;
    background-position: center;
    background-size: contain;
    flex-shrink: 0;
}
__ICON_CSS_RULES__

/* Centered workspace column with compact spacing so all 4 cards fit above fold */
.main .block-container,
[data-testid="stMainBlockContainer"] {
    max-width: 780px !important;
    padding-top: 2.85rem !important;
    padding-bottom: 6.2rem !important;
    padding-left: 1.5rem !important;
    padding-right: 1.5rem !important;
}

/* Sidebar layout & clean scroll */
section[data-testid="stSidebar"] {
    background-color: var(--ds-sidebar) !important;
    border-right: 1px solid var(--ds-border) !important;
}
section[data-testid="stSidebar"] > div:first-child {
    padding-top: 1rem !important;
    padding-bottom: 1.25rem !important;
}
section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    overflow-y: auto;
}
section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
    padding: 0.2rem 1rem 1.4rem 1rem !important;
}
section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
    gap: 0.48rem !important;
}

/* Sidebar brand */
.ds-brand {
    display: flex;
    align-items: center;
    gap: 0.52rem;
    padding: 0.1rem 0 0.45rem 0;
}
.ds-brand-icon {
    width: 30px;
    height: 30px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(145deg, #FFFFFF 0%, #EAE4DA 100%);
    border: 1px solid var(--ds-border);
    flex-shrink: 0;
}
.ds-brand-name {
    font-size: 1.05rem;
    font-weight: 600;
    letter-spacing: -0.03em;
    color: var(--ds-charcoal);
    line-height: 1;
}

/* Compact divider & section label */
.ds-divider {
    height: 1px;
    background-color: var(--ds-border);
    margin: 0.55rem 0;
}
.ds-section-label {
    font-size: 0.67rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--ds-muted);
    margin: 0.2rem 0 0.15rem 0;
}

/* Primary New Conversation button (scoped strictly to primary button) */
section[data-testid="stSidebar"] button[kind="primary"],
section[data-testid="stSidebar"] [data-testid="stBaseButton-primary"] {
    background: linear-gradient(180deg, #262626 0%, #171717 100%) !important;
    border: 1px solid #171717 !important;
    border-radius: 8px !important;
    color: #FFFFFF !important;
    font-size: 0.82rem !important;
    font-weight: 500 !important;
    padding: 0.46rem 0.75rem !important;
    min-height: 2.35rem !important;
    box-shadow: 0 1px 2px rgba(23, 23, 23, 0.14) !important;
    transition: opacity 0.14s ease, transform 0.12s ease !important;
}
section[data-testid="stSidebar"] button[kind="primary"] *,
section[data-testid="stSidebar"] [data-testid="stBaseButton-primary"] * {
    color: #FFFFFF !important;
}
section[data-testid="stSidebar"] button[kind="primary"]:hover,
section[data-testid="stSidebar"] [data-testid="stBaseButton-primary"]:hover {
    opacity: 0.91 !important;
    background: #171717 !important;
}

/* Sidebar secondary buttons */
section[data-testid="stSidebar"] button[kind="secondary"],
section[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"],
section[data-testid="stSidebar"] .stDownloadButton > button {
    background-color: var(--ds-card) !important;
    color: var(--ds-charcoal) !important;
    border: 1px solid var(--ds-border) !important;
    border-radius: 8px !important;
    font-size: 0.79rem !important;
    font-weight: 500 !important;
    padding: 0.36rem 0.65rem !important;
    min-height: 2.05rem !important;
    box-shadow: none !important;
}
section[data-testid="stSidebar"] button[kind="secondary"] *,
section[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"] *,
section[data-testid="stSidebar"] .stDownloadButton > button * {
    color: var(--ds-charcoal) !important;
}
section[data-testid="stSidebar"] button[kind="secondary"]:hover,
section[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"]:hover,
section[data-testid="stSidebar"] .stDownloadButton > button:hover {
    border-color: var(--ds-charcoal) !important;
    background-color: var(--ds-card) !important;
}

/* Compact remove & dismiss icon buttons */
.st-key-dismiss_feedback button,
[class*="st-key-rm_"] button {
    background: transparent !important;
    border: none !important;
    color: var(--ds-muted) !important;
    padding: 0.1rem 0.35rem !important;
    min-height: 1.5rem !important;
    font-size: 0.88rem !important;
    line-height: 1 !important;
}
.st-key-dismiss_feedback button *,
[class*="st-key-rm_"] button * {
    color: var(--ds-muted) !important;
}
.st-key-dismiss_feedback button:hover,
[class*="st-key-rm_"] button:hover {
    background: rgba(23, 23, 23, 0.06) !important;
    color: var(--ds-charcoal) !important;
}

/* Compact document rows */
.ds-doc-row {
    padding: 0.38rem 0.45rem;
    border-radius: 7px;
    border: 1px solid transparent;
    transition: background-color 0.12s ease;
    overflow-wrap: anywhere;
    word-break: break-word;
}
.ds-doc-row:hover {
    background-color: rgba(23, 23, 23, 0.04);
}
.ds-doc-top {
    display: flex;
    align-items: flex-start;
    gap: 0.4rem;
    font-size: 0.79rem;
    font-weight: 500;
    color: var(--ds-charcoal);
    line-height: 1.3;
}
.ds-doc-title {
    white-space: normal;
    overflow-wrap: anywhere;
    word-break: break-word;
    line-height: 1.3;
    flex: 1;
    min-width: 0;
}
.ds-doc-meta {
    display: flex;
    align-items: center;
    gap: 0.32rem;
    font-size: 0.69rem;
    color: var(--ds-muted);
    padding-left: 1.28rem;
    margin-top: 0.14rem;
}
.ds-dot {
    width: 6px;
    height: 6px;
    border-radius: 999px;
    flex-shrink: 0;
}
.ds-dot-ok { background-color: var(--ds-sem-ok); }
.ds-dot-off { background-color: #B4B2AC; }
.ds-tag {
    font-size: 0.62rem;
    font-weight: 500;
    color: var(--ds-muted);
    background-color: rgba(23, 23, 23, 0.06);
    padding: 0.08rem 0.36rem;
    border-radius: 4px;
    margin-left: auto;
    margin-top: 0.05rem;
    white-space: nowrap;
    flex-shrink: 0;
}
.ds-tag-upload {
    color: var(--ds-charcoal);
    background-color: var(--ds-beige);
}

/* File uploader clean minimal styling */
section[data-testid="stSidebar"] [data-testid="stFileUploader"] label p {
    font-size: 0.75rem !important;
    font-weight: 500 !important;
    color: var(--ds-charcoal) !important;
}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {
    background-color: var(--ds-card) !important;
    border: 1px dashed var(--ds-border-hover) !important;
    border-radius: 9px !important;
    padding: 0.65rem 0.6rem !important;
}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzoneInstructions"] span,
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzoneInstructions"] small {
    font-size: 0.7rem !important;
    color: var(--ds-muted) !important;
}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button {
    background-color: var(--ds-grey) !important;
    color: var(--ds-charcoal) !important;
    border: 1px solid var(--ds-border) !important;
    border-radius: 6px !important;
    font-size: 0.72rem !important;
    font-weight: 500 !important;
    padding: 0.25rem 0.6rem !important;
}
section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button * {
    color: var(--ds-charcoal) !important;
}

/* Compact dismissible feedback notice */
.ds-feedback {
    font-size: 0.72rem;
    line-height: 1.4;
    padding: 0.42rem 0.55rem;
    border-radius: 7px;
    border: 1px solid var(--ds-border);
    background-color: var(--ds-card);
    color: var(--ds-charcoal);
    overflow-wrap: anywhere;
    word-break: break-word;
}
.ds-feedback-warn {
    border-color: #E3D3B2;
    background-color: #FCF8EE;
    color: var(--ds-sem-warn);
}
.ds-feedback-ok {
    border-color: #C9DDD1;
    background-color: #F4F9F6;
    color: var(--ds-sem-ok);
}

/* Context panel rows */
.ds-ctx-row {
    display: flex;
    justify-content: space-between;
    gap: 0.5rem;
    padding: 0.22rem 0;
    border-bottom: 1px solid var(--ds-border);
    font-size: 0.74rem;
}
.ds-ctx-row:last-child { border-bottom: none; }
.ds-ctx-k { color: var(--ds-muted); }
.ds-ctx-v {
    color: var(--ds-charcoal);
    font-weight: 500;
    text-align: right;
    overflow-wrap: anywhere;
}

/* Sidebar radio */
section[data-testid="stSidebar"] [data-testid="stRadio"] label p {
    font-size: 0.77rem !important;
    color: var(--ds-charcoal) !important;
}

/* Sidebar footer */
.ds-sidebar-foot {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    font-size: 0.69rem;
    color: var(--ds-muted);
    padding-top: 0.15rem;
}

/* Main workspace header */
.ds-topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding-bottom: 0.75rem;
    margin-bottom: 1.1rem;
    border-bottom: 1px solid var(--ds-border);
}
.ds-topbar-title {
    font-size: 1.08rem;
    font-weight: 600;
    letter-spacing: -0.02em;
    color: var(--ds-charcoal);
    margin: 0;
    line-height: 1.25;
}
.ds-scope-pill {
    font-size: 0.72rem;
    font-weight: 500;
    color: var(--ds-muted);
    background-color: var(--ds-grey);
    border: 1px solid var(--ds-border);
    padding: 0.18rem 0.58rem;
    border-radius: 999px;
    white-space: nowrap;
}

/* Empty hero with subtle warm beige / ivory / silver radial mesh glow (compact for laptop viewport) */
.ds-hero {
    position: relative;
    text-align: center;
    padding: 1.35rem 1.1rem 1.15rem 1.1rem;
    margin-bottom: 0.45rem;
    border-radius: 16px;
    background:
        radial-gradient(circle at 30% 25%, rgba(222, 210, 192, 0.42), transparent 58%),
        radial-gradient(circle at 75% 30%, rgba(234, 233, 229, 0.72), transparent 55%),
        radial-gradient(circle at 52% 95%, rgba(23, 23, 23, 0.045), transparent 60%),
        rgba(255, 255, 255, 0.45);
    border: 1px solid rgba(224, 222, 217, 0.7);
}
.ds-hero-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 42px;
    height: 42px;
    border-radius: 11px;
    background: linear-gradient(145deg, #FFFFFF 0%, #ECE5DA 100%);
    border: 1px solid var(--ds-border);
    box-shadow: 0 2px 8px rgba(23, 23, 23, 0.05);
    margin-bottom: 0.65rem;
}
.ds-hero-title {
    font-size: 1.72rem;
    font-weight: 600;
    letter-spacing: -0.035em;
    color: var(--ds-charcoal);
    margin: 0 0 0.25rem 0;
    line-height: 1.15;
}
.ds-hero-sub {
    font-size: 0.9rem;
    color: var(--ds-muted);
    margin: 0;
    font-weight: 400;
}

/* Suggested question 2x2 cards (compact so both rows stay visible above composer) */
[class*="st-key-qcard_"] {
    background-color: var(--ds-card) !important;
    border: 1px solid var(--ds-border) !important;
    border-radius: 11px !important;
    padding: 0.72rem 0.88rem 0.48rem 0.88rem !important;
    min-height: 5.9rem !important;
    display: flex !important;
    flex-direction: column !important;
    justify-content: space-between !important;
    transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease !important;
    box-shadow: 0 1px 2px rgba(23, 23, 23, 0.02) !important;
}
[class*="st-key-qcard_"]:hover {
    border-color: var(--ds-charcoal) !important;
    box-shadow: 0 4px 14px rgba(23, 23, 23, 0.05) !important;
    transform: translateY(-1px);
}
[class*="st-key-qcard_"] [data-testid="stVerticalBlock"] {
    gap: 0.45rem !important;
}
.ds-qcard-head {
    display: flex;
    align-items: center;
    gap: 0.48rem;
}
.ds-qcard-icon {
    width: 28px;
    height: 28px;
    border-radius: 7px;
    background-color: var(--ds-bg);
    border: 1px solid var(--ds-border);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
}
.ds-qcard-cat {
    font-size: 0.87rem;
    font-weight: 600;
    color: var(--ds-charcoal);
    letter-spacing: -0.01em;
    line-height: 1.2;
}
.ds-qcard-desc {
    font-size: 0.8rem;
    color: var(--ds-muted);
    margin: 0.28rem 0 0 0;
    line-height: 1.38;
    text-align: left;
}
[class*="st-key-qcard_"] button {
    background: transparent !important;
    border: none !important;
    border-top: 1px solid var(--ds-grey) !important;
    border-radius: 0 !important;
    padding: 0.42rem 0 0.05rem 0 !important;
    min-height: 1.65rem !important;
    justify-content: flex-start !important;
    box-shadow: none !important;
}
[class*="st-key-qcard_"] button p {
    font-size: 0.76rem !important;
    font-weight: 500 !important;
    color: var(--ds-muted) !important;
    text-align: left !important;
}
[class*="st-key-qcard_"] button:hover p {
    color: var(--ds-charcoal) !important;
}

/* Conversation messages */
.ds-user-row {
    display: flex;
    justify-content: flex-end;
    margin: 0.75rem 0 0.55rem 0;
}
.ds-user-bubble {
    background-color: var(--ds-grey);
    color: var(--ds-charcoal);
    padding: 0.65rem 0.95rem;
    border-radius: 14px 14px 4px 14px;
    font-size: 0.9rem;
    line-height: 1.5;
    max-width: 78%;
    overflow-wrap: anywhere;
    word-break: break-word;
    border: 1px solid var(--ds-border);
}

.ds-asst-wrap {
    display: flex;
    align-items: flex-start;
    gap: 0.68rem;
    margin: 0.55rem 0 0.15rem 0;
}
.ds-asst-avatar {
    width: 26px;
    height: 26px;
    border-radius: 7px;
    background: linear-gradient(145deg, #FFFFFF 0%, #EDE7DD 100%);
    border: 1px solid var(--ds-border);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    margin-top: 0.1rem;
}
.ds-asst-status {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    font-size: 0.72rem;
    font-weight: 500;
    margin-bottom: 0.25rem;
}
.ds-st-verified { color: var(--ds-sem-ok); }
.ds-st-excluded { color: var(--ds-sem-err); }
.ds-st-missing { color: var(--ds-sem-warn); }
.ds-st-error { color: var(--ds-sem-err); }

/* Clean native Streamlit chat_message override for assistant stream */
div[data-testid="stChatMessage"] {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0.2rem 0 0.3rem 0 !important;
    gap: 0.65rem !important;
}
div[data-testid="stChatMessage"] [data-testid="stChatMessageContent"] p {
    font-size: 0.91rem !important;
    line-height: 1.62 !important;
    color: var(--ds-charcoal) !important;
    overflow-wrap: anywhere;
}

/* Inline neutral notice */
.ds-notice {
    font-size: 0.78rem;
    color: var(--ds-muted);
    background-color: var(--ds-card);
    border: 1px solid var(--ds-border);
    border-radius: 8px;
    padding: 0.48rem 0.72rem;
    margin-bottom: 0.85rem;
}
.ds-notice-warn {
    color: var(--ds-sem-warn);
    background-color: #FCF8EE;
    border-color: #E3D3B2;
}

/* Expandable policy reference & context panels */
div[data-testid="stExpander"] {
    background-color: var(--ds-card) !important;
    border: 1px solid var(--ds-border) !important;
    border-radius: 9px !important;
    box-shadow: none !important;
}
div[data-testid="stExpander"] details summary p {
    font-size: 0.78rem !important;
    font-weight: 500 !important;
    color: var(--ds-charcoal) !important;
}
.ds-ref-item {
    padding: 0.48rem 0;
    border-bottom: 1px solid var(--ds-grey);
}
.ds-ref-item:last-child { border-bottom: none; padding-bottom: 0.08rem; }
.ds-ref-head {
    font-size: 0.74rem;
    color: var(--ds-muted);
    margin-bottom: 0.25rem;
    overflow-wrap: anywhere;
}
.ds-ref-head strong {
    color: var(--ds-charcoal);
    font-weight: 600;
}
.ds-ref-quote {
    font-size: 0.81rem;
    line-height: 1.5;
    color: #2E2E2E;
    border-left: 2px solid var(--ds-beige);
    padding-left: 0.7rem;
    margin: 0.2rem 0 0 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    word-break: break-word;
}
.ds-tech {
    margin-top: 0.28rem;
    font-size: 0.69rem;
    color: var(--ds-muted);
}
.ds-tech summary { cursor: pointer; user-select: none; }
.ds-tech code {
    font-size: 0.67rem;
    background-color: var(--ds-grey);
    padding: 0.06rem 0.28rem;
    border-radius: 4px;
    color: var(--ds-charcoal);
}

/* Transparent sticky outer bottom area; preserve Streamlit's native stChatInput layout */
div[data-testid="stBottom"],
div[data-testid="stBottom"] > div,
[data-testid="stBottomBlockContainer"],
[data-testid="stBottomBlockContainer"] > div {
    background: transparent !important;
    background-color: transparent !important;
    box-shadow: none !important;
}
div[data-testid="stBottom"] {
    padding: 0.25rem 0 1rem 0 !important;
}
[data-testid="stBottomBlockContainer"] {
    max-width: 780px !important;
    padding: 0 1.5rem !important;
    margin: 0 auto !important;
}
div[data-testid="stChatInput"] {
    width: 100% !important;
    max-width: 730px !important;
    margin: 0 auto !important;
    background-color: var(--ds-card) !important;
    border: 1px solid var(--ds-border) !important;
    border-radius: 14px !important;
    box-shadow: 0 2px 12px rgba(23, 23, 23, 0.06) !important;
    padding: 0.15rem 0.3rem 0.15rem 0.5rem !important;
}
div[data-testid="stChatInput"]:focus-within {
    border-color: var(--ds-charcoal) !important;
    box-shadow: 0 3px 16px rgba(23, 23, 23, 0.09) !important;
}
div[data-testid="stChatInput"] > div,
div[data-testid="stChatInput"] [data-baseweb="base-input"],
div[data-testid="stChatInput"] [data-baseweb="textarea"] {
    background-color: transparent !important;
    border: none !important;
    box-shadow: none !important;
}
div[data-testid="stChatInput"] textarea {
    background-color: transparent !important;
    color: var(--ds-charcoal) !important;
    font-size: 0.9rem !important;
    text-align: left !important;
}
div[data-testid="stChatInput"] textarea::placeholder {
    color: #9A9891 !important;
    text-align: left !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"],
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"] > div {
    background-color: transparent !important;
    border: none !important;
    box-shadow: none !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"] {
    background-color: var(--ds-charcoal) !important;
    color: #FFFFFF !important;
    border-radius: 999px !important;
    border: none !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"]:focus-visible {
    outline: 2px solid var(--ds-charcoal) !important;
    outline-offset: 2px !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"] svg {
    fill: currentColor !important;
    stroke: none !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"] svg path[fill="none"],
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"] svg rect[fill="none"] {
    fill: none !important;
    stroke: none !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"]:disabled {
    background-color: var(--ds-grey) !important;
    color: #A3A3A3 !important;
}
div[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"]:disabled svg {
    fill: currentColor !important;
    stroke: none !important;
}

/* Subtle footer */
.ds-footer {
    text-align: center;
    font-size: 0.72rem;
    color: var(--ds-muted);
    margin-top: 0.85rem;
    padding-top: 0.15rem;
}

/* Responsive mobile & tablet adjustments */
@media (max-width: 768px) {
    .main .block-container,
    [data-testid="stMainBlockContainer"] {
        padding-top: 3.4rem !important;
        padding-left: 0.9rem !important;
        padding-right: 0.9rem !important;
    }
    .ds-topbar {
        flex-direction: column;
        align-items: flex-start;
        gap: 0.35rem;
    }
    .ds-hero {
        padding: 1.65rem 0.9rem 1.35rem 0.9rem;
    }
    .ds-hero-title {
        font-size: 1.48rem;
    }
    .ds-user-bubble {
        max-width: 92%;
    }
}
</style>
"""
st.html(CUSTOM_CSS.replace("__ICON_CSS_RULES__", ICON_CSS_RULES))


# ---------------------------------------------------------------------------
# Secrets & Cached Default Policies
# ---------------------------------------------------------------------------
def _get_config(key: str, default: str = "") -> str:
    """Read config from environment variables first, falling back to st.secrets."""
    value = os.getenv(key)
    if value:
        return value.strip()
    try:
        secret_val = st.secrets.get(key)
        if secret_val:
            return str(secret_val).strip()
    except Exception:
        pass
    return default


@st.cache_resource(show_spinner=False)
def load_default_policies() -> tuple[list[PolicyChunk], list[DocumentRecord]]:
    """Extract and cache built-in Drive-Safe assessment policies once per process."""
    chunks, summary = load_policy_documents(DOCUMENTS_DIR)
    records = [
        DocumentRecord(
            doc_id=p.get("doc_id", p["policy_name"][:8]),
            sha256=p.get("sha256", ""),
            filename=p.get("filename", p["source_file"]),
            policy_name=p["policy_name"],
            policy_code=p.get("policy_code", ""),
            page_count=p["page_count"],
            chunk_count=p["chunk_count"],
            table_row_count=p.get("table_row_count", 0),
            is_default=True,
            status="Indexed",
        )
        for p in summary.get("policies", [])
    ]
    return chunks, records


# ---------------------------------------------------------------------------
# Session State & Dynamic Knowledge Base Management
# ---------------------------------------------------------------------------
def init_session_state() -> None:
    """Initialize all session-scoped state for chat, memory, and uploaded PDFs."""
    if "memory" not in st.session_state:
        st.session_state.memory = ConversationMemory()
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "queued_question" not in st.session_state:
        st.session_state.queued_question = None
    if "uploaded_docs" not in st.session_state:
        st.session_state.uploaded_docs = []
    if "upload_feedback" not in st.session_state:
        st.session_state.upload_feedback = []
    if "processed_upload_tokens" not in st.session_state:
        st.session_state.processed_upload_tokens = set()
    if "uploader_key" not in st.session_state:
        st.session_state.uploader_key = 0
    if "kb_scope" not in st.session_state:
        st.session_state.kb_scope = "Default policies only"
    if "active_kb_fingerprint" not in st.session_state:
        st.session_state.active_kb_fingerprint = None
    if "kb_notice" not in st.session_state:
        st.session_state.kb_notice = None
    if "cached_retriever" not in st.session_state:
        st.session_state.cached_retriever = None


def clear_conversation() -> None:
    """Reset all chat messages and contextual memory."""
    st.session_state.messages = []
    st.session_state.memory.reset()
    st.session_state.queued_question = None
    st.session_state.kb_notice = None


def restore_default_policies() -> None:
    """Remove all session-uploaded PDFs and restore default assessment policies."""
    st.session_state.uploaded_docs = []
    st.session_state.upload_feedback = []
    st.session_state.processed_upload_tokens = set()
    st.session_state.kb_scope = "Default policies only"
    st.session_state.uploader_key += 1
    st.session_state.memory.reset()
    st.session_state.kb_notice = "Restored default policies. Conversation context was reset."


def remove_uploaded_doc(doc_id: str) -> None:
    """Remove one user-uploaded document from this session."""
    removed_name = ""
    remaining = []
    for entry in st.session_state.uploaded_docs:
        if entry["record"].doc_id == doc_id:
            removed_name = entry["record"].filename
        else:
            remaining.append(entry)
    st.session_state.uploaded_docs = remaining
    if not remaining:
        st.session_state.kb_scope = "Default policies only"
    st.session_state.uploader_key += 1
    if removed_name:
        st.session_state.upload_feedback = [("info", f"Removed {removed_name}.")]


def process_uploaded_files(
    uploaded_files: list[Any],
    default_records: list[DocumentRecord],
) -> None:
    """Validate and dynamically index newly uploaded PDFs strictly in session memory."""
    if not uploaded_files:
        return

    existing_hashes: set[str] = {r.sha256 for r in default_records if r.sha256}
    existing_hashes.update(entry["record"].sha256 for entry in st.session_state.uploaded_docs)

    feedback: list[tuple[str, str]] = []
    added_any = False

    for uf in uploaded_files:
        raw_bytes = uf.getvalue()
        file_hash = compute_sha256(raw_bytes)
        token = f"{uf.name}:{file_hash}"
        if token in st.session_state.processed_upload_tokens:
            continue

        st.session_state.processed_upload_tokens.add(token)
        chunks, record = ingest_uploaded_pdf(
            pdf_bytes=raw_bytes,
            filename=uf.name,
            existing_hashes=existing_hashes,
        )
        if chunks and record.status == "Indexed":
            st.session_state.uploaded_docs.append({"record": record, "chunks": chunks})
            existing_hashes.add(record.sha256)
            added_any = True
            scope_hint = (
                " Switch scope to 'Include uploaded policies' to query it."
                if st.session_state.kb_scope == "Default policies only"
                else ""
            )
            feedback.append(
                ("ok", f"Indexed {record.filename} ({record.page_count}p).{scope_hint}")
            )
        else:
            feedback.append(
                ("warn", f"{record.filename}: {record.error or 'Could not index file.'}")
            )

    if feedback:
        st.session_state.upload_feedback = feedback
    if added_any:
        st.session_state.uploader_key += 1


def get_active_retriever(
    default_chunks: list[PolicyChunk],
    default_records: list[DocumentRecord],
) -> tuple[PolicyRetriever, list[DocumentRecord]]:
    """Build or reuse the BM25 index matching the current active knowledge base scope."""
    include_uploads = (
        st.session_state.kb_scope == "Include uploaded policies"
        and bool(st.session_state.uploaded_docs)
    )
    active_records = list(default_records)
    active_chunks = list(default_chunks)

    if include_uploads:
        for entry in st.session_state.uploaded_docs:
            active_records.append(entry["record"])
            active_chunks.extend(entry["chunks"])

    fingerprint = (
        include_uploads,
        tuple(r.sha256 for r in active_records),
    )

    if st.session_state.active_kb_fingerprint != fingerprint:
        prev_fp = st.session_state.active_kb_fingerprint
        st.session_state.cached_retriever = PolicyRetriever(active_chunks)
        st.session_state.active_kb_fingerprint = fingerprint
        if prev_fp is not None:
            had_context = bool(
                st.session_state.memory.context.turn_count
                or st.session_state.memory.context.engine_capacity_cc is not None
                or st.session_state.memory.context.selected_policy is not None
            )
            if had_context:
                st.session_state.memory.reset()
                st.session_state.kb_notice = (
                    "Active knowledge base changed — conversation context was reset to avoid stale answers."
                )

    return st.session_state.cached_retriever, active_records


def build_export_log(active_records: list[DocumentRecord]) -> str:
    """Serialize the current conversation with full technical reference metadata."""
    payload = {
        "application": "drivesafe.",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "retrieval_scope": st.session_state.kb_scope,
        "active_documents": [
            {
                "filename": r.filename,
                "policy_name": r.policy_name,
                "page_count": r.page_count,
                "chunk_count": r.chunk_count,
                "is_default": r.is_default,
            }
            for r in active_records
        ],
        "context": st.session_state.memory.get_display_context(),
        "turns": [],
    }
    for msg in st.session_state.messages:
        if msg["role"] == "user":
            payload["turns"].append({"role": "user", "message": msg["content"]})
        else:
            payload["turns"].append(
                {
                    "role": "assistant",
                    "reply": msg["content"],
                    "is_supported": msg.get("is_supported", False),
                    "needs_clarification": msg.get("needs_clarification", False),
                    "answer_type": msg.get("answer_type", ""),
                    "source_quote": msg.get("source_quote", ""),
                    "references": msg.get("references", []),
                    "error": msg.get("error"),
                }
            )
    return json.dumps(payload, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Message Rendering
# ---------------------------------------------------------------------------
def render_assistant_message(msg: dict[str, Any]) -> None:
    """Render an assistant turn with monochrome shield avatar, status, and clean references."""
    is_supported = msg.get("is_supported", False)
    needs_clarification = msg.get("needs_clarification", False)
    answer_type = msg.get("answer_type", "supported_fact")
    error_text = msg.get("error")
    references = msg.get("references", [])
    source_quote = msg.get("source_quote", "")

    if error_text:
        status_html = f'<div class="ds-asst-status ds-st-error">{_ico("alert", 12)}<span>Temporary error</span></div>'
    elif needs_clarification or answer_type == "needs_clarification":
        status_html = f'<div class="ds-asst-status ds-st-missing">{_ico("info", 12)}<span>More details needed</span></div>'
    elif is_supported and answer_type == "supported_exclusion":
        status_html = f'<div class="ds-asst-status ds-st-excluded">{_ico("ban", 12)}<span>Explicit policy exclusion</span></div>'
    elif is_supported:
        status_html = f'<div class="ds-asst-status ds-st-verified">{_ico("check", 12)}<span>Verified from policy</span></div>'
    else:
        status_html = f'<div class="ds-asst-status ds-st-missing">{_ico("info", 12)}<span>Not found in active policies</span></div>'

    col_av, col_body = st.columns([0.075, 0.925], gap="small")
    with col_av:
        st.html(f'<div class="ds-asst-avatar">{_ico("shield-check", 14)}</div>')
    with col_body:
        st.html(status_html)
        if error_text:
            st.html(f'<div class="ds-notice ds-notice-warn">{html.escape(msg["content"])}</div>')
        else:
            st.markdown(msg["content"])

        if (is_supported or needs_clarification or answer_type == "needs_clarification") and not error_text and (references or source_quote):
            with st.expander("View policy reference"):
                if references:
                    items_html = []
                    for ref in references:
                        doc_label = html.escape(ref.get("policy_name", "Policy Document"))
                        file_label = html.escape(ref.get("source_file", "") or "")
                        page_num = html.escape(str(ref.get("page_number", "")))
                        section_label = html.escape(ref.get("section_heading", ""))
                        quote_text = html.escape(ref.get("source_quote", ""))
                        chunk_id = html.escape(ref.get("chunk_id", ""))
                        source_suffix = (
                            f" ({file_label})"
                            if file_label and file_label.lower() not in doc_label.lower()
                            else ""
                        )
                        items_html.append(
                            f'<div class="ds-ref-item">'
                            f'<div class="ds-ref-head"><strong>{doc_label}</strong>{source_suffix} &middot; Page {page_num} &middot; {section_label}</div>'
                            f'<blockquote class="ds-ref-quote">{quote_text}</blockquote>'
                            f'<details class="ds-tech"><summary>Technical reference details</summary>'
                            f'Evidence ID: <code>{chunk_id}</code>'
                            f'{f" &middot; File: <code>{file_label}</code>" if file_label else ""}'
                            f"</details></div>"
                        )
                    st.html("".join(items_html))
                elif source_quote:
                    st.html(f'<blockquote class="ds-ref-quote">{html.escape(source_quote)}</blockquote>')


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------
init_session_state()

try:
    default_chunks, default_records = load_default_policies()
    kb_load_error = None
except Exception as exc:
    default_chunks, default_records = [], []
    kb_load_error = str(exc)

api_key = _get_config("GEMINI_API_KEY")
model_name = _get_config("GEMINI_MODEL", "gemini-3.5-flash-lite")

if not kb_load_error:
    retriever, active_records = get_active_retriever(default_chunks, default_records)
else:
    retriever, active_records = None, []

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.html(
        f'<div class="ds-brand">'
        f'<span class="ds-brand-icon">{_ico("shield-check", 16)}</span>'
        f'<span class="ds-brand-name">drivesafe.</span>'
        f"</div>"
    )

    if st.button("New Conversation", key="clear_chat_btn", type="primary", use_container_width=True):
        clear_conversation()
        st.rerun()

    st.html('<div class="ds-divider"></div>')
    st.html('<div class="ds-section-label">Knowledge Base</div>')

    if kb_load_error:
        st.error(f"Could not load default policies: {kb_load_error}")
    else:
        include_uploads = (
            st.session_state.kb_scope == "Include uploaded policies"
            and bool(st.session_state.uploaded_docs)
        )

        # Compact default document list (technical chunk counts hidden from default view)
        for rec in default_records:
            st.html(
                f'<div class="ds-doc-row">'
                f'<div class="ds-doc-top">{_ico("file", 14)}'
                f'<span class="ds-doc-title" title="{html.escape(rec.policy_name)}">{html.escape(rec.policy_name)}</span>'
                f'<span class="ds-tag">Default</span></div>'
                f'<div class="ds-doc-meta"><span class="ds-dot ds-dot-ok"></span>'
                f"<span>Indexed &middot; {rec.page_count}p</span></div></div>"
            )

        # Uploaded session documents with remove button
        for entry in st.session_state.uploaded_docs:
            rec = entry["record"]
            dot_cls = "ds-dot-ok" if include_uploads else "ds-dot-off"
            state_lbl = "Active" if include_uploads else "Inactive"
            c_info, c_rm = st.columns([5.2, 0.8], gap="small")
            with c_info:
                st.html(
                    f'<div class="ds-doc-row">'
                    f'<div class="ds-doc-top">{_ico("file", 14)}'
                    f'<span class="ds-doc-title" title="{html.escape(rec.filename)}">{html.escape(rec.policy_name)}</span>'
                    f'<span class="ds-tag ds-tag-upload">Uploaded</span></div>'
                    f'<div class="ds-doc-meta"><span class="ds-dot {dot_cls}"></span>'
                    f"<span>{state_lbl} &middot; {rec.page_count}p</span></div></div>"
                )
            with c_rm:
                if st.button("×", key=f"rm_{rec.doc_id}", help=f"Remove {rec.filename}"):
                    remove_uploaded_doc(rec.doc_id)
                    st.rerun()

        # Upload control
        uploaded_files = st.file_uploader(
            "Upload Policy PDF",
            type=["pdf"],
            accept_multiple_files=True,
            key=f"pdf_uploader_{st.session_state.uploader_key}",
            help="Add motor insurance PDFs (max 10 MB each). Session only.",
        )
        if uploaded_files:
            prev_len = len(st.session_state.uploaded_docs)
            process_uploaded_files(uploaded_files, default_records)
            if len(st.session_state.uploaded_docs) != prev_len:
                st.rerun()

        # Compact dismissible feedback / duplicate warning
        if st.session_state.upload_feedback:
            fb_col, x_col = st.columns([5.2, 0.8], gap="small")
            with fb_col:
                parts = []
                for level, msg in st.session_state.upload_feedback:
                    cls = "ds-feedback-ok" if level == "ok" else ("ds-feedback-warn" if level == "warn" else "")
                    parts.append(f'<div class="ds-feedback {cls}">{html.escape(msg)}</div>')
                st.html("".join(parts))
            with x_col:
                if st.button("×", key="dismiss_feedback", help="Dismiss notice"):
                    st.session_state.upload_feedback = []
                    st.rerun()

        # Active retrieval scope toggle (shown when uploaded docs exist)
        if st.session_state.uploaded_docs:
            selected_scope = st.radio(
                "Active knowledge base",
                options=["Default policies only", "Include uploaded policies"],
                index=0 if st.session_state.kb_scope == "Default policies only" else 1,
                key="scope_radio",
            )
            if selected_scope != st.session_state.kb_scope:
                st.session_state.kb_scope = selected_scope
                st.rerun()

            if st.button("Restore Default Policies", key="restore_defaults_btn", use_container_width=True):
                restore_default_policies()
                st.rerun()

        # Quiet collapsible index metadata (keeps chunk counts available without clutter)
        with st.expander("Index details", expanded=False):
            meta_rows = "".join(
                f'<div class="ds-ctx-row"><span class="ds-ctx-k">{html.escape(r.policy_name)}</span>'
                f'<span class="ds-ctx-v">{r.chunk_count} chunks</span></div>'
                for r in active_records
            )
            st.html(meta_rows)

    st.html('<div class="ds-divider"></div>')

    with st.expander("Conversation context", expanded=False):
        ctx = st.session_state.memory.get_display_context()
        rows_html = "".join(
            f'<div class="ds-ctx-row"><span class="ds-ctx-k">{html.escape(k)}</span>'
            f'<span class="ds-ctx-v">{html.escape(v)}</span></div>'
            for k, v in ctx.items()
        )
        st.html(rows_html)

    if st.session_state.messages:
        st.download_button(
            label="Export conversation",
            data=build_export_log(active_records),
            file_name="drivesafe_conversation_log.json",
            mime="application/json",
            key="download_log_btn",
            use_container_width=True,
        )

    st.html('<div class="ds-divider"></div>')
    dot_cls = "ds-dot-ok" if api_key else "ds-dot-off"
    status_lbl = "Connected" if api_key else "API key missing"
    st.html(
        f'<div class="ds-sidebar-foot"><span class="ds-dot {dot_cls}"></span>'
        f'<span>{status_lbl} &middot; {html.escape(model_name)}</span></div>'
    )


# ---------------------------------------------------------------------------
# Main Workspace
# ---------------------------------------------------------------------------
default_cnt = sum(1 for r in active_records if r.is_default)
upload_cnt = sum(1 for r in active_records if not r.is_default)
scope_pill = (
    f"{default_cnt} default policies"
    if upload_cnt == 0
    else f"{default_cnt} default + {upload_cnt} uploaded"
)

st.html(
    f'<div class="ds-topbar">'
    f'<h1 class="ds-topbar-title">Policy workspace</h1>'
    f'<span class="ds-scope-pill">{html.escape(scope_pill)}</span>'
    f"</div>"
)

if not api_key:
    st.html(
        '<div class="ds-notice ds-notice-warn">'
        "Gemini API key is not configured. Add <code>GEMINI_API_KEY</code> and "
        "<code>GEMINI_MODEL</code> to your local <code>.env</code> file or Streamlit secrets."
        "</div>"
    )

if st.session_state.kb_notice:
    st.html(f'<div class="ds-notice">{html.escape(st.session_state.kb_notice)}</div>')

# Empty conversation state with warm mesh hero & 2x2 suggested question cards
if not st.session_state.messages:
    st.html(
        f'<div class="ds-hero">'
        f'<div class="ds-hero-icon">{_ico("shield-check", 21)}</div>'
        f'<h2 class="ds-hero-title">Clarity in every policy.</h2>'
        f'<p class="ds-hero-sub">Your insurance documents, understood.</p>'
        f"</div>"
    )

    col_left, col_right = st.columns(2, gap="small")
    for idx, card in enumerate(SUGGESTED_CARDS):
        target_col = col_left if idx % 2 == 0 else col_right
        with target_col:
            with st.container(key=f"qcard_{card['key']}"):
                st.html(
                    f'<div class="ds-qcard-head">'
                    f'<span class="ds-qcard-icon">{_ico(card["icon_name"], 15)}</span>'
                    f'<span class="ds-qcard-cat">{html.escape(card["category"])}</span></div>'
                    f'<p class="ds-qcard-desc">{html.escape(card["subtitle"])}</p>'
                )
                if st.button("Ask →", key=f"qbtn_{card['key']}", use_container_width=True):
                    st.session_state.queued_question = card["question"]
                    st.rerun()

# Conversation thread
for message in st.session_state.messages:
    if message["role"] == "user":
        st.html(
            f'<div class="ds-user-row">'
            f'<div class="ds-user-bubble">{html.escape(message["content"])}</div></div>'
        )
    else:
        render_assistant_message(message)

# Subtle editorial footer
st.html('<div class="ds-footer">Grounded in your documents. Backed by evidence.</div>')

# Sticky chat composer
prompt = st.chat_input("Ask anything about your policy...")
if not prompt and st.session_state.queued_question:
    prompt = st.session_state.queued_question
    st.session_state.queued_question = None

if prompt:
    st.session_state.kb_notice = None
    st.session_state.messages.append({"role": "user", "content": prompt})
    st.html(
        f'<div class="ds-user-row">'
        f'<div class="ds-user-bubble">{html.escape(prompt)}</div></div>'
    )

    if retriever is None:
        response = ChatbotResponse(
            reply="Policy documents could not be loaded. Please check the documents folder.",
            source_quote="",
            is_supported=False,
            references=[],
            answer_type="unsupported",
            error=kb_load_error or "Knowledge base unavailable",
        )
    else:
        chatbot = DriveSafeChatbot(
            retriever=retriever,
            api_key=api_key,
            model_name=model_name,
        )
        with st.spinner("Reviewing your policy documents..."):
            response = chatbot.answer(prompt, st.session_state.memory)

    assistant_record = {
        "role": "assistant",
        "content": response.reply or UNSUPPORTED_FALLBACK_REPLY,
        "is_supported": response.is_supported,
        "needs_clarification": response.needs_clarification,
        "answer_type": response.answer_type,
        "source_quote": response.source_quote,
        "references": [ref.model_dump() for ref in response.references],
        "error": response.error,
    }
    render_assistant_message(assistant_record)
    st.session_state.messages.append(assistant_record)
    st.rerun()

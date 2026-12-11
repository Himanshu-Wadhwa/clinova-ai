"""Minimal Streamlit UI.

Runs against the same ``ClinicalService`` the API uses, so the demo behaves
identically with and without a server. Set ``API_BASE_URL`` and it switches to
HTTP calls against ``app.api:app`` instead - that is the Phase 1/2 path, and it
is why the UI never imports a tool module directly.

    uv run streamlit run app/ui.py
"""

from __future__ import annotations

from typing import Any, cast

import streamlit as st

from app import __version__
from app.config import get_settings
from app.contracts import ChatResponse, ModeBanner
from app.telemetry import new_id

_HTTP_PREFIX = "/v1/chat"


def banner_markdown(banner: ModeBanner) -> str:
    """Compose the mode banner. Pure, so a test can assert on it without a browser."""
    return (
        f"**{banner.app_mode.upper()} MODE** - {banner.label}\n\n"
        f"corpus_class=`{banner.corpus_class}` | "
        f"authoritative=`{str(banner.authoritative).lower()}`"
    )


def render_response(payload: dict[str, Any]) -> None:
    """Draw one answer plus its citations and disclaimer."""
    response = ChatResponse.model_validate(payload)
    st.markdown(response.answer)
    if response.citations:
        st.subheader("Evidence")
        for citation in response.citations:
            with st.container():
                st.markdown(
                    f"`[{citation.evidence_id}]` **{citation.title}** "
                    f"({citation.source_type}, score {citation.score:.4f})"
                )
                if citation.quote:
                    excerpt = citation.quote[:240].rstrip()
                    if len(citation.quote) > 240:
                        excerpt += " ..."
                    st.caption(f'> "{excerpt}"')
    if response.replayed:
        st.info("Replayed from the idempotency ledger for this Idempotency-Key.")
    st.caption(response.disclaimer)


def _service_or_none() -> Any:
    from app.service import get_service

    return get_service()


def _ask_via_service(question: str, session_id: str | None) -> dict[str, Any]:
    service = _service_or_none()
    response = service.chat(
        session_id=session_id,
        message=question,
        top_k=st.session_state.get("top_k", 4),
        idempotency_key=new_id("ui"),
    )
    return cast(dict[str, Any], response.model_dump(mode="json"))


def _ask_via_http(question: str, session_id: str | None, base_url: str) -> dict[str, Any]:
    """Used once a deployed API exists. In Phase 0 this only fires if you opt in."""
    import httpx

    payload: dict[str, Any] = {"message": question, "top_k": st.session_state.get("top_k", 4)}
    if session_id:
        payload["session_id"] = session_id
    with httpx.Client(base_url=base_url, timeout=20.0) as client:
        if not st.session_state.get("session_id"):
            created = client.post("/v1/sessions")
            created.raise_for_status()
            st.session_state["session_id"] = created.json()["session_id"]
            payload["session_id"] = created.json()["session_id"]
        response = client.post(
            _HTTP_PREFIX, json=payload, headers={"Idempotency-Key": new_id("ui")}
        )
        response.raise_for_status()
        return cast(dict[str, Any], response.json())


def main() -> None:
    st.set_page_config(page_title="Clinova AI", page_icon="+", layout="wide")
    settings = get_settings()

    st.title("Clinova AI")
    st.caption(f"Clinical Research & Drug Intelligence Agent - v{__version__}, Phase 0")

    service = _service_or_none()
    state = service.readiness()
    if not state.ready:
        st.error("Fixture corpus failed validation. The service cannot answer.")
        for check in state.checks:
            st.write(f"- `{check.name}`: {check.detail}")
        return

    st.warning(banner_markdown(service.describe_mode()))
    corpus = state.corpus
    st.caption(
        f"Corpus `{corpus.get('corpus_id')}` - {corpus.get('studies')} studies, "
        f"{corpus.get('labels')} drug labels, {corpus.get('chunks')} indexed chunks."
    )

    if st.session_state.get("session_id") is None:
        st.session_state["session_id"] = service.create_session().session_id
    st.sidebar.header("Session")
    st.sidebar.code(st.session_state["session_id"], language="text")
    top_k = st.sidebar.slider("Evidence depth (top_k)", 1, 10, 4)
    st.session_state["top_k"] = top_k
    use_http = st.sidebar.toggle("Call the API over HTTP", value=False)
    st.sidebar.caption("HTTP mode needs `uv run uvicorn app.api:app` and API_BASE_URL set.")

    history: list[dict[str, Any]] = st.session_state.setdefault("history", [])
    for turn in history:
        with st.chat_message("user"):
            st.write(turn["question"])
        with st.chat_message("assistant"):
            render_response(turn["payload"])

    question = st.chat_input("Ask about the Type 2 Diabetes research corpus")
    if not question:
        st.stop()

    base_url = settings.api_base_url.strip()
    with st.chat_message("user"):
        st.write(question)
    with st.chat_message("assistant"):
        try:
            if use_http and base_url:
                payload = _ask_via_http(question, st.session_state.get("session_id"), base_url)
            else:
                payload = _ask_via_service(question, st.session_state.get("session_id"))
        except Exception as exc:  # surfaced, never swallowed
            st.error(f"Request failed: {type(exc).__name__}: {exc}")
            return
        st.session_state["session_id"] = payload["session_id"]
        history.append({"question": question, "payload": payload})
        render_response(payload)


if __name__ == "__main__":
    main()

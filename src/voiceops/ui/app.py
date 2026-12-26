
import os
from pathlib import Path

import requests
import streamlit as st

from voiceops.ui.approval_messages import approval_outcome_message

DEFAULT_API_URL = os.getenv(
    "VOICEOPS_API_URL",
    "http://localhost:8000/api/v1",
)

LIVEKIT_FRONTEND_DIR = Path(__file__).parent / "livekit_frontend"
LIVEKIT_BUNDLE_PATH = LIVEKIT_FRONTEND_DIR / "dist" / "index.js"

if not LIVEKIT_BUNDLE_PATH.is_file():
    raise FileNotFoundError(
        "LiveKit frontend bundle not found at "
        f"{LIVEKIT_BUNDLE_PATH}. Build it once with:\n"
        "  cd src/voiceops/ui/livekit_frontend && npm ci && npm run build"
    )

LIVEKIT_COMPONENT_JS = LIVEKIT_BUNDLE_PATH.read_text(encoding="utf-8")

livekit_voice_component = st.components.v2.component(
    name="voiceops_livekit",
    html="""
        <div class="voiceops-livekit">
            <div class="voiceops-controls">
                <button id="connect-voice" type="button">
                    Connect
                </button>

                <button id="disconnect-voice" type="button" disabled>
                    Disconnect
                </button>

                <button id="mute-microphone" type="button" disabled>
                    Mute microphone
                </button>

                <button id="enable-audio" type="button" hidden>
                    Enable speaker audio
                </button>
            </div>

            <p id="voice-status" role="status">
                Ready to connect
            </p>

            <p id="voice-error" role="alert" hidden></p>
        </div>
    """,
    css="""
        .voiceops-controls {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
        }

        .voiceops-controls button {
            padding: 8px 14px;
            border-radius: 8px;
            border: 1px solid #888;
            cursor: pointer;
        }

        .voiceops-controls button:disabled {
            opacity: 0.45;
            cursor: not-allowed;
        }

        #voice-status {
            margin-top: 12px;
            font-size: 14px;
        }

        #voice-error {
            color: #d32f2f;
            font-size: 14px;
        }
    """,
    js=LIVEKIT_COMPONENT_JS,
)


def initialize_session_state() -> None:
    """Initialize chat and authentication state."""
    defaults = {
        "messages": [
            {
                "role": "assistant",
                "content": (
                    "Hello! Welcome to VoiceOps.\n\n"
                    "I'm your warehouse operations assistant. "
                    "You can ask me about inventory, orders, shipments, "
                    "and warehouse SOPs."
                ),
            }
        ],
        "access_token": None,
        "user": None,
        "conversation_id": None,
        "livekit_credentials": None,
        "approval_decision_notice": None,
    }

    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def get_api_url() -> str:
    """Read the FastAPI base URL from the sidebar."""

    return st.sidebar.text_input(
        "FastAPI URL",
        value=DEFAULT_API_URL,
    ).strip().rstrip("/")


def render_login(api_url: str) -> None:
    """Display login and logout controls."""

    st.sidebar.subheader("Account")

    if st.session_state.access_token:
        user = st.session_state.user or {}

        st.sidebar.success(
            f"Logged in as {user.get('full_name', 'User')}"
        )
        st.sidebar.caption(f"Role: {user.get('role', 'unknown')}")

        if st.sidebar.button("Logout", use_container_width=True):
            st.session_state.access_token = None
            st.session_state.user = None
            st.session_state.messages = []
            st.session_state.conversation_id = None
            st.session_state.livekit_credentials = None
            st.rerun()

        return

    with st.sidebar.form("login_form"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")

        submitted = st.form_submit_button(
            "Login",
            use_container_width=True,
        )

    if submitted:
        if not email.strip() or not password:
            st.sidebar.warning("Enter your email and password.")
            return

        try:
            response = requests.post(
                f"{api_url}/auth/login",
                json={
                    "email": email.strip(),
                    "password": password,
                },
                timeout=15,
            )
            response.raise_for_status()

            data = response.json()

            st.session_state.access_token = data["access_token"]
            st.session_state.user = data["user"]

            st.rerun()

        except requests.RequestException:
            st.sidebar.error(
                "Login failed. Check your credentials and API connection."
            )


def render_sidebar(api_url: str) -> None:
    """Display application information and authentication."""

    with st.sidebar:
        st.title("VoiceOps")
        st.caption("Warehouse & Supply Chain Assistant")
        st.divider()

    render_login(api_url)

    st.sidebar.divider()
    st.sidebar.caption("Text Chat: Available")
    st.sidebar.caption("Microphone Input: Available")
    st.sidebar.caption("Speech-to-Text: Available")
    st.sidebar.caption("VoiceOps Development Build")


def send_chat_message(api_url: str, message: str) -> dict:
    """Send an authenticated message within the current conversation."""

    response = requests.post(
        f"{api_url}/chat",
        json={
            "message": message,
            "conversation_id": st.session_state.conversation_id,
        },
        headers={
            "Authorization": f"Bearer {st.session_state.access_token}"
        },
        timeout=120,
    )

    response.raise_for_status()
    return response.json()


def submit_approval_decision(
    api_url: str,
    approval_id: str,
    action: str,
    reason: str | None = None,
) -> None:
    """Submit an approval decision through the authenticated API."""

    payload = {}

    if action == "reject":
        payload["reason"] = reason

    try:
        response = requests.post(
            f"{api_url}/approvals/{approval_id}/{action}",
            json=payload if action == "reject" else None,
            headers={
                "Authorization": (
                    f"Bearer {st.session_state.access_token}"
                )
            },
            timeout=20,
        )
        response.raise_for_status()

        result = response.json()

        message_type, message = approval_outcome_message(
            result.get("status", "unknown"),
            result.get("failure_reason"),
        )

        st.session_state.approval_decision_notice = {
            "type": message_type,
            "message": message,
        }

        st.rerun()

    except requests.HTTPError as exc:
        detail = "The API rejected this decision."

        if exc.response is not None:
            try:
                detail = exc.response.json().get("detail", detail)
            except ValueError:
                pass

        st.error(f"Approval decision failed: {detail}")

    except requests.RequestException:
        st.error("Could not connect to the VoiceOps API.")


def render_approvals(api_url: str) -> None:
    """Display approval requests and authorized decision controls."""

    if not st.session_state.access_token:
        return

    user = st.session_state.user or {}
    user_id = str(user.get("id", ""))
    role = user.get("role", "")

    can_decide = role in {"admin", "warehouse_manager"}

    st.subheader("Approval Center")

    notice = st.session_state.approval_decision_notice

    if notice:
        message_type = notice["type"]
        message = notice["message"]

        if message_type == "success":
            st.success(message)
        elif message_type == "warning":
            st.warning(message)
        else:
            st.info(message)

        st.session_state.approval_decision_notice = None

    if st.button("Refresh approvals", key="refresh_approvals"):
        st.rerun()

    try:
        response = requests.get(
            f"{api_url}/approvals",
            headers={
                "Authorization": (
                    f"Bearer {st.session_state.access_token}"
                )
            },
            params={"limit": 100, "offset": 0},
            timeout=20,
        )
        response.raise_for_status()
        approvals = response.json()

    except requests.HTTPError as exc:
        status_code = (
            exc.response.status_code
            if exc.response is not None
            else "unknown"
        )
        st.error(
            f"Could not load approvals (HTTP {status_code})."
        )
        return

    except requests.RequestException:
        st.error("Could not connect to the approvals API.")
        return

    if not approvals:
        st.info("There are no approval requests to display.")
        return

    for approval in approvals:
        approval_id = str(approval["id"])
        requester_id = str(approval["requested_by"])
        is_requester = requester_id == user_id
        approval_status = approval["status"]

        with st.container():
            st.divider()

            st.markdown(
                f"**Approval:** `{approval_id}`"
            )
            st.write(f"**Status:** {approval_status}")
            st.write(f"**Order ID:** `{approval.get('order_id')}`")
            st.write(
                f"**Warehouse ID:** `{approval['warehouse_id']}`"
            )
            st.write(f"**Requested by:** `{requester_id}`")
            st.write(f"**Expires at:** {approval['expires_at']}")

            if approval.get("decision_reason"):
                st.write(
                    f"**Decision reason:** "
                    f"{approval['decision_reason']}"
                )

            if approval.get("failure_reason"):
                st.warning(
                    f"**Failure reason:** "
                    f"{approval['failure_reason']}"
                )

            if approval_status != "pending":
                continue

            if not can_decide:
                st.info(
                    "This request is awaiting an authorized "
                    "warehouse manager or admin."
                )
                continue

            if is_requester:
                st.warning(
                    "You submitted this request. "
                    "You cannot approve or reject your own request."
                )
                continue

            approve_column, reject_column = st.columns(2)

            with approve_column:
                if st.button(
                    "Approve",
                    key=f"approve_{approval_id}",
                    type="primary",
                    use_container_width=True,
                ):
                    submit_approval_decision(
                        api_url,
                        approval_id,
                        "approve",
                    )

            with reject_column:
                with st.form(
                    key=f"reject_form_{approval_id}"
                ):
                    reason = st.text_input(
                        "Rejection reason",
                        max_chars=500,
                        key=f"reject_reason_{approval_id}",
                    )

                    rejected = st.form_submit_button(
                        "Reject",
                        use_container_width=True,
                    )

                    if rejected:
                        if not reason.strip():
                            st.warning(
                                "Enter a reason before rejecting."
                            )
                        else:
                            submit_approval_decision(
                                api_url,
                                approval_id,
                                "reject",
                                reason.strip(),
                            )


def request_livekit_token(api_url: str) -> dict:
    """Request a short-lived LiveKit token using the authenticated session."""

    response = requests.post(
        f"{api_url}/voice/token",
        headers={
            "Authorization": f"Bearer {st.session_state.access_token}"
        },
        timeout=15,
    )

    response.raise_for_status()

    data = response.json()

    server_url = data.get("server_url")
    participant_token = data.get("participant_token")

    if not server_url or not participant_token:
        raise ValueError("The backend returned invalid LiveKit credentials.")

    return {
        "server_url": server_url,
        "participant_token": participant_token,
    }


def request_audio_transcription(
    api_url: str,
    audio_bytes: bytes,
) -> str:
    """Upload a WAV recording and return its transcript."""

    response = requests.post(
        f"{api_url}/transcribe",
        files={
            "audio": (
                "recording.wav",
                audio_bytes,
                "audio/wav",
            )
        },
        headers={
            "Authorization": f"Bearer {st.session_state.access_token}"
        },
        timeout=(10, 300),
    )

    response.raise_for_status()

    data = response.json()
    transcript = data.get("transcript")

    if not isinstance(transcript, str) or not transcript.strip():
        raise ValueError("The backend returned an empty transcript.")

    return transcript.strip()



def render_audio_input(
    is_authenticated: bool,
    api_url: str,
) -> str | None:
    """Record audio, transcribe it, and let the user review the text."""

    st.subheader("Voice Input")

    recorded_audio = st.audio_input(
        "Record a voice message",
        sample_rate=16000,
        disabled=not is_authenticated,
        key="voice_recording",
    )

    if recorded_audio is not None:
        st.audio(recorded_audio, format="audio/wav")

        if st.button(
            "Transcribe recording",
            disabled=not is_authenticated,
            key="transcribe_recording_button",
        ):
            audio_bytes = recorded_audio.getvalue()

            with st.spinner("Converting speech to text..."):
                try:
                    transcript = request_audio_transcription(
                        api_url,
                        audio_bytes,
                    )

                    st.session_state.audio_transcript_editor = transcript
                    st.session_state.audio_transcript = transcript

                except requests.Timeout:
                    st.error(
                        "Transcription timed out. "
                        "The backend took too long to respond."
                    )

                except requests.ConnectionError as exc:
                    st.error(
                        f"Could not connect to FastAPI: {exc}"
                    )

                except requests.HTTPError as exc:
                    status_code = (
                        exc.response.status_code
                        if exc.response is not None
                        else "unknown"
                    )
                    st.error(
                        f"Transcription failed (HTTP {status_code})."
                    )

                except requests.RequestException as exc:
                    st.error(
                        f"Transcription request failed: {exc}"
                    )

                except (KeyError, ValueError):
                    st.error(
                        "The backend returned an invalid transcription."
                    )

    if "audio_transcript" not in st.session_state:
        return None

    st.subheader("Review Transcription")

    transcript = st.text_area(
        "You can correct the transcript before sending it:",
        key="audio_transcript_editor",
        height=120,
    )

    if st.button(
        "Send transcript",
        type="primary",
        key="send_audio_transcript_button",
    ):
        if not transcript.strip():
            st.warning("The transcript cannot be empty.")
            return None

        return transcript.strip()

    return None



def render_chat(api_url: str) -> None:
    """Display chat history and handle text and audio input."""

    st.title("VoiceOps Warehouse Assistant")
    st.caption(
        "Your AI-powered warehouse and supply chain operations assistant."
    )
    st.divider()

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

            if message.get("evidence"):
                with st.expander("Investigation evidence"):
                    st.json(message["evidence"])

    is_authenticated = bool(st.session_state.access_token)

    if not is_authenticated:
        st.info("Please log in from the sidebar to start chatting.")

    render_livekit_voice(
        api_url,
        is_authenticated,
    )

    st.divider()

    # Microphone recording and speech-to-text
    audio_prompt = render_audio_input(
        is_authenticated,
        api_url,
    )

    st.divider()

    # Text chat
    prompt = audio_prompt

    if prompt is None:
        prompt = st.chat_input(
            "Ask about inventory, orders, shipments, or SOPs...",
            disabled=not is_authenticated,
        )

    if audio_prompt is not None:
        st.session_state.pop("audio_transcript", None)

    if not prompt:
        return

    st.session_state.messages.append(
        {"role": "user", "content": prompt}
    )

    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner("Investigating your request..."):
            try:
                result = send_chat_message(api_url, prompt)

                st.session_state.conversation_id = result["conversation_id"]

                answer = result["answer"]
                evidence = result.get("evidence", [])

                st.markdown(answer)

                if result.get("clarification_required"):
                    st.info(
                        "I need a little more information to continue."
                    )

                if evidence:
                    with st.expander("Investigation evidence"):
                        st.json(evidence)

                if result.get("status") in {"partial", "failed"}:
                    st.warning(
                        f"Investigation status: {result['status']}"
                    )

                assistant_message = {
                    "role": "assistant",
                    "content": answer,
                    "evidence": evidence,
                }

            except requests.HTTPError as exc:
                status_code = (
                    exc.response.status_code
                    if exc.response is not None
                    else "unknown"
                )

                answer = (
                    f"The backend returned an error "
                    f"(HTTP {status_code}). Please try again."
                )

                st.error(answer)

                assistant_message = {
                    "role": "assistant",
                    "content": answer,
                }

            except requests.RequestException as exc:
                answer = (
                    f"Chat request failed: {type(exc).__name__}: {exc}"
                )

                st.error(answer)

                assistant_message = {
                    "role": "assistant",
                    "content": answer,
                }

            except (KeyError, ValueError):
                answer = "The backend returned an unexpected response."
                st.error(answer)

                assistant_message = {
                    "role": "assistant",
                    "content": answer,
                }

    st.session_state.messages.append(assistant_message)

def render_livekit_voice(
    api_url: str,
    is_authenticated: bool,
) -> None:
    """Render the browser-based LiveKit voice connection."""

    st.subheader("Real-Time Voice Assistant")

    if not is_authenticated:
        st.info("Log in to enable real-time voice conversations.")
        return

    credentials = st.session_state.livekit_credentials

    if credentials is None:
        if st.button(
            "Prepare voice connection",
            key="prepare_livekit_connection",
        ):
            try:
                with st.spinner("Preparing secure voice connection..."):
                    st.session_state.livekit_credentials = (
                        request_livekit_token(api_url)
                    )

                credentials = st.session_state.livekit_credentials

            except requests.HTTPError as exc:
                status_code = (
                    exc.response.status_code
                    if exc.response is not None
                    else "unknown"
                )
                st.error(
                    f"Could not prepare voice connection (HTTP {status_code})."
                )
                return

            except requests.RequestException:
                st.error("Could not connect to the VoiceOps API.")
                return

            except (KeyError, ValueError):
                st.error("The backend returned invalid voice credentials.")
                return

    if credentials is not None:
        st.caption(
            "Connect your microphone to speak with the VoiceOps voice agent."
        )

        livekit_voice_component(
            data=credentials,
            key="voiceops_livekit_browser",
            width="stretch",
            height=160,
        )

        if st.button(
            "Refresh voice access",
            key="refresh_livekit_credentials",
        ):
            try:
                st.session_state.livekit_credentials = (
                    request_livekit_token(api_url)
                )
                st.rerun()

            except requests.RequestException:
                st.error("Could not refresh your voice connection.")


def main() -> None:
    """Run the VoiceOps Streamlit application."""

    st.set_page_config(
        page_title="VoiceOps",
        page_icon="📦",
        layout="wide",
    )

    initialize_session_state()

    api_url = get_api_url()

    render_sidebar(api_url)
    render_approvals(api_url)
    render_chat(api_url)


main()

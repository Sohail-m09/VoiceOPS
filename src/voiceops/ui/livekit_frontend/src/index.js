
import { Room, RoomEvent, Track } from "livekit-client";

export default function (component) {
    const { parentElement, data } = component;

    const connectButton = parentElement.querySelector("#connect-voice");
    const disconnectButton = parentElement.querySelector("#disconnect-voice");
    const muteButton = parentElement.querySelector("#mute-microphone");
    const audioButton = parentElement.querySelector("#enable-audio");
    const statusElement = parentElement.querySelector("#voice-status");
    const errorElement = parentElement.querySelector("#voice-error");

    let room = null;
    let muted = false;
    let disposed = false;

    function setStatus(message) {
        statusElement.textContent = message;
    }

    function showError(message) {
        errorElement.textContent = message;
        errorElement.hidden = !message;
    }

    function handleTrackSubscribed(track, publication, participant) {
        console.log("[VoiceOps] Remote track subscribed:", {
            kind: track.kind,
            source: publication?.source,
            participant: participant?.identity,
        });

        if (track.kind !== Track.Kind.Audio) {
            return;
        }

        setStatus("Agent audio track received. Testing playback...");

        const audioElement = track.attach();

        audioElement.autoplay = true;
        audioElement.playsInline = true;
        audioElement.volume = 1;
        audioElement.style.display = "none";

        audioElement.addEventListener("playing", () => {
            console.log("[VoiceOps] Agent audio is playing.");
            setStatus("Agent audio is playing.");
        });

        audioElement.addEventListener("error", (event) => {
            console.error("[VoiceOps] Audio element error:", event);
            showError("The browser received an audio track but could not play it.");
        });

        parentElement.appendChild(audioElement);

        audioElement.play()
            .then(() => {
                console.log("[VoiceOps] Audio playback started.");
            })
            .catch((error) => {
                console.error("[VoiceOps] Audio playback failed:", error);
                showError(
                    "Agent audio was received, but browser playback failed. Try Enable speaker audio."
                );
                audioButton.hidden = false;
            });
    }

    function handleTrackUnsubscribed(track) {
        track.detach().forEach((element) => element.remove());
    }

    async function connectVoice() {
        if (room || disposed) {
            return;
        }

        if (!data?.server_url || !data?.participant_token) {
            showError("Voice connection credentials are unavailable.");
            return;
        }

        connectButton.disabled = true;
        showError("");
        setStatus("Connecting to VoiceOps...");

        try {
            room = new Room({
                adaptiveStream: true,
                dynacast: true,
            });

            room.on(RoomEvent.TrackSubscribed, handleTrackSubscribed);
            room.on(RoomEvent.TrackUnsubscribed, handleTrackUnsubscribed);

            room.on(RoomEvent.ParticipantConnected, (participant) => {
                console.log(
                    "[VoiceOps] Remote participant connected:",
                    participant.identity
                );
            });

            room.on(RoomEvent.ParticipantDisconnected, (participant) => {
                console.log(
                    "[VoiceOps] Remote participant disconnected:",
                    participant.identity
                );
            });

            room.on(RoomEvent.AudioPlaybackStatusChanged, () => {
                console.log(
                    "[VoiceOps] Audio playback allowed:",
                    room.canPlaybackAudio
                );

                audioButton.hidden = room.canPlaybackAudio;
            });

            room.on(RoomEvent.Disconnected, () => {
                setStatus("Disconnected");
                connectButton.disabled = false;
                disconnectButton.disabled = true;
                muteButton.disabled = true;
                room = null;
            });

            await room.connect(
                data.server_url,
                data.participant_token,
            );

            if (disposed) {
                await room.disconnect();
                return;
            }

            await room.localParticipant.setMicrophoneEnabled(true);

            console.log(
                "[VoiceOps] Connected. Remote participants:",
                room.remoteParticipants.size
            );

            setStatus("Connected - microphone active. Waiting for agent audio...");
            disconnectButton.disabled = false;
            muteButton.disabled = false;
            audioButton.hidden = room.canPlaybackAudio;

        } catch (error) {
            console.error("LiveKit connection failed:", error);

            showError(
                error instanceof Error
                    ? error.message
                    : "Could not connect to LiveKit.",
            );

            setStatus("Connection failed");

            if (room) {
                await room.disconnect();
                room = null;
            }

            connectButton.disabled = false;
            disconnectButton.disabled = true;
            muteButton.disabled = true;
        }
    }

    async function disconnectVoice() {
        if (!room) {
            return;
        }

        setStatus("Disconnecting...");

        const activeRoom = room;
        room = null;

        await activeRoom.disconnect();

        connectButton.disabled = false;
        disconnectButton.disabled = true;
        muteButton.disabled = true;
        audioButton.hidden = true;

        setStatus("Disconnected");
    }

    async function toggleMicrophone() {
        if (!room) {
            return;
        }

        try {
            muted = !muted;

            await room.localParticipant.setMicrophoneEnabled(!muted);

            muteButton.textContent = muted
                ? "Unmute microphone"
                : "Mute microphone";

            setStatus(muted ? "Microphone muted" : "Microphone active");

        } catch (error) {
            showError("Could not change microphone state.");
            console.error(error);
        }
    }

    async function enableAudioPlayback() {
        if (!room) {
            return;
        }

        try {
            await room.startAudio();
            audioButton.hidden = true;
        } catch (error) {
            showError("Browser audio playback could not be enabled.");
            console.error(error);
        }
    }

    connectButton.addEventListener("click", connectVoice);
    disconnectButton.addEventListener("click", disconnectVoice);
    muteButton.addEventListener("click", toggleMicrophone);
    audioButton.addEventListener("click", enableAudioPlayback);

    return () => {
        disposed = true;

        connectButton.removeEventListener("click", connectVoice);
        disconnectButton.removeEventListener("click", disconnectVoice);
        muteButton.removeEventListener("click", toggleMicrophone);
        audioButton.removeEventListener("click", enableAudioPlayback);

        if (room) {
            room.disconnect();
            room = null;
        }
    };
}

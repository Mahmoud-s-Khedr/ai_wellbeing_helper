import { useEffect, useMemo, useRef, useState } from "react";
import { initializeApp, getApps } from "firebase/app";
import { getAuth, signInAnonymously } from "firebase/auth";

const MAX_RECONNECT = 5;
const MAX_AUDIO_BYTES = 1_000_000; // 1 MB max per incoming audio chunk
const MAX_TRANSCRIPT_CHARS = 2_000; // max chars per speech transcript chunk
const AUTH_MODE = (import.meta.env.VITE_AUTH_MODE ?? "firebase")
  .trim()
  .toLowerCase();
const LOCAL_USER_ID = import.meta.env.VITE_LOCAL_USER_ID?.trim() || "local-user";

const STYLE_OPTIONS = [
  {
    label: "Short and concise",
    value: "Keep your responses very brief, under 2 sentences.",
  },
  {
    label: "Detailed and empathetic",
    value: "Provide detailed, empathetic, and thoughtful responses.",
  },
];

function getSpeechRecognitionConstructor() {
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

function resolveWsUrl() {
  const explicitUrl = import.meta.env.VITE_WS_URL?.trim();
  if (explicitUrl) {
    return explicitUrl;
  }
  if (import.meta.env.PROD) {
    throw new Error("Missing VITE_WS_URL for production deployment.");
  }
  if (window.location.protocol === "file:") {
    return "ws://127.0.0.1:8000/ws";
  }
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws`;
}

function resolveBackendBaseUrl(wsUrl) {
  try {
    const ws = new URL(wsUrl, window.location.href);
    const protocol = ws.protocol === "wss:" ? "https:" : "http:";
    return `${protocol}//${ws.host}`;
  } catch {
    return window.location.origin;
  }
}

function resolveCalmCardUrl(rawCalmCardUrl, wsUrl) {
  if (!rawCalmCardUrl || rawCalmCardUrl.startsWith("data:")) {
    return "";
  }
  if (/^https?:\/\//.test(rawCalmCardUrl)) {
    return rawCalmCardUrl;
  }
  if (rawCalmCardUrl.startsWith("/")) {
    return `${resolveBackendBaseUrl(wsUrl)}${rawCalmCardUrl}`;
  }
  return rawCalmCardUrl;
}

function getFirebaseAuth() {
  const firebaseConfig = {
    apiKey: import.meta.env.VITE_FIREBASE_API_KEY,
    authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN,
    projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
    storageBucket: import.meta.env.VITE_FIREBASE_STORAGE_BUCKET,
    messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID,
    appId: import.meta.env.VITE_FIREBASE_APP_ID,
  };

  const requiredEnvMap = {
    apiKey: "VITE_FIREBASE_API_KEY",
    authDomain: "VITE_FIREBASE_AUTH_DOMAIN",
    projectId: "VITE_FIREBASE_PROJECT_ID",
    appId: "VITE_FIREBASE_APP_ID",
  };
  const missing = Object.entries(requiredEnvMap)
    .filter(([key]) => !firebaseConfig[key])
    .map(([, envVar]) => envVar);
  if (missing.length) {
    throw new Error(`Missing Firebase configuration: ${missing.join(", ")}`);
  }

  const app = getApps()[0] ?? initializeApp(firebaseConfig);
  return getAuth(app);
}

function decodePcmToFloat32(arrayBuffer) {
  const int16Array = new Int16Array(arrayBuffer);
  const float32Array = new Float32Array(int16Array.length);
  for (let i = 0; i < int16Array.length; i += 1) {
    float32Array[i] = int16Array[i] / 32768;
  }
  return float32Array;
}

export default function App() {
  const [status, setStatus] = useState("Disconnected");
  const [isConnected, setIsConnected] = useState(false);
  const [isConnecting, setIsConnecting] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [styleInstruction, setStyleInstruction] = useState(STYLE_OPTIONS[0].value);
  const [memoryConsent, setMemoryConsent] = useState(false);
  const [seeModeEnabled, setSeeModeEnabled] = useState(false);
  const [crisisVisible, setCrisisVisible] = useState(false);
  const [summaryData, setSummaryData] = useState(null);
  const [calmCardUrl, setCalmCardUrl] = useState("");
  const [logs, setLogs] = useState([]);
  const [userId, setUserId] = useState("");
  const [speechTranscriptSupported, setSpeechTranscriptSupported] = useState(true);

  const isRecordingRef = useRef(false);
  const isConnectedRef = useRef(false);
  const wsRef = useRef(null);
  const activeWsUrlRef = useRef("");
  const reconnectAttemptsRef = useRef(0);
  const shouldReconnectRef = useRef(true);

  const audioContextRef = useRef(null);
  const workletNodeRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const speechRecognitionRef = useRef(null);
  const lastInterimTranscriptRef = useRef("");
  const lastFinalTranscriptRef = useRef("");
  const transcriptWarningShownRef = useRef(false);

  const playbackContextRef = useRef(null);
  const nextPlayTimeRef = useRef(0);

  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const cameraStreamRef = useRef(null);
  const seeModeIntervalRef = useRef(null);
  const logsEndRef = useRef(null);

  const statusClass = useMemo(
    () => (isConnected ? "status-dot connected" : "status-dot disconnected"),
    [isConnected],
  );

  const addLog = (message) => {
    setLogs((prev) => [...prev, message].slice(-250));
  };

  useEffect(() => {
    isRecordingRef.current = isRecording;
  }, [isRecording]);

  useEffect(() => {
    isConnectedRef.current = isConnected;
  }, [isConnected]);

  useEffect(() => {
    setSpeechTranscriptSupported(Boolean(getSpeechRecognitionConstructor()));
  }, []);

  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  const sendTranscriptChunk = (text, isFinal) => {
    const cleanText = text.trim().slice(0, MAX_TRANSCRIPT_CHARS);
    if (!cleanText || wsRef.current?.readyState !== WebSocket.OPEN) {
      return;
    }
    wsRef.current.send(
      JSON.stringify({
        type: "text",
        text: cleanText,
        source: "speech_transcript",
        is_final: isFinal,
      }),
    );
  };

  const stopTranscriptStreaming = () => {
    const recognition = speechRecognitionRef.current;
    if (!recognition) {
      return;
    }
    recognition.onresult = null;
    recognition.onerror = null;
    recognition.onend = null;
    speechRecognitionRef.current = null;
    try {
      recognition.stop();
    } catch {
      // Ignore stop failures when recognition was already inactive.
    }
  };

  const startTranscriptStreaming = () => {
    const SpeechRecognitionCtor = getSpeechRecognitionConstructor();
    if (!SpeechRecognitionCtor) {
      setSpeechTranscriptSupported(false);
      if (!transcriptWarningShownRef.current) {
        addLog(
          "Speech transcript unavailable in this browser; crisis checks rely on explicit text input.",
        );
        transcriptWarningShownRef.current = true;
      }
      return;
    }

    setSpeechTranscriptSupported(true);
    const recognition = new SpeechRecognitionCtor();
    recognition.lang = "en-US";
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;

    recognition.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        const transcript = result[0]?.transcript?.trim() ?? "";
        if (!transcript) {
          continue;
        }
        if (result.isFinal) {
          if (transcript !== lastFinalTranscriptRef.current) {
            sendTranscriptChunk(transcript, true);
            lastFinalTranscriptRef.current = transcript;
          }
          lastInterimTranscriptRef.current = "";
          continue;
        }
        if (transcript !== lastInterimTranscriptRef.current) {
          sendTranscriptChunk(transcript, false);
          lastInterimTranscriptRef.current = transcript;
        }
      }
    };

    recognition.onerror = (event) => {
      if (event.error !== "aborted" && event.error !== "no-speech") {
        addLog(`Speech transcript error: ${event.error}`);
      }
    };

    recognition.onend = () => {
      if (!isRecordingRef.current) {
        return;
      }
      try {
        recognition.start();
      } catch {
        // Ignore intermittent browser start errors; onend may retrigger.
      }
    };

    speechRecognitionRef.current = recognition;
    try {
      recognition.start();
    } catch (error) {
      addLog(`Speech transcript start failed: ${error.message}`);
      speechRecognitionRef.current = null;
    }
  };

  const stopSeeMode = () => {
    if (seeModeIntervalRef.current) {
      window.clearInterval(seeModeIntervalRef.current);
      seeModeIntervalRef.current = null;
    }
    if (cameraStreamRef.current) {
      cameraStreamRef.current.getTracks().forEach((track) => track.stop());
      cameraStreamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
  };

  const stopRecording = async (sendEndOfTurn = true) => {
    setIsRecording(false);
    stopTranscriptStreaming();
    lastInterimTranscriptRef.current = "";
    lastFinalTranscriptRef.current = "";

    if (workletNodeRef.current) {
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }
    if (audioContextRef.current) {
      await audioContextRef.current.close();
      audioContextRef.current = null;
    }

    if (sendEndOfTurn && wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "end_of_turn" }));
    }
  };

  const closeSocket = () => {
    if (wsRef.current) {
      const ws = wsRef.current;
      wsRef.current = null;
      activeWsUrlRef.current = "";
      ws.onopen = null;
      ws.onmessage = null;
      ws.onclose = null;
      ws.onerror = null;
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.close();
      }
    }
  };

  useEffect(() => {
    return () => {
      shouldReconnectRef.current = false;
      closeSocket();
      void stopRecording(false);
      stopTranscriptStreaming();
      stopSeeMode();
      if (playbackContextRef.current) {
        void playbackContextRef.current.close();
        playbackContextRef.current = null;
      }
    };
  }, []);

  const initPlayback = () => {
    if (!playbackContextRef.current) {
      playbackContextRef.current = new AudioContext({ sampleRate: 24000 });
      nextPlayTimeRef.current = playbackContextRef.current.currentTime;
    }
  };

  const resetPlayback = async () => {
    if (playbackContextRef.current) {
      await playbackContextRef.current.close();
      playbackContextRef.current = null;
      nextPlayTimeRef.current = 0;
    }
    initPlayback();
  };

  const playAudioChunk = (arrayBuffer) => {
    const playbackContext = playbackContextRef.current;
    if (!playbackContext) {
      return;
    }

    const float32Array = decodePcmToFloat32(arrayBuffer);
    const audioBuffer = playbackContext.createBuffer(1, float32Array.length, 24000);
    audioBuffer.getChannelData(0).set(float32Array);

    const source = playbackContext.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(playbackContext.destination);

    if (nextPlayTimeRef.current < playbackContext.currentTime) {
      nextPlayTimeRef.current = playbackContext.currentTime;
    }
    source.start(nextPlayTimeRef.current);
    nextPlayTimeRef.current += audioBuffer.duration;
  };

  const handleServerMessage = (message) => {
    if (message.type === "session_started") {
      setStatus("Connected");
      setIsConnected(true);
      setIsConnecting(false);
      setUserId(message.user_id ?? "");
      reconnectAttemptsRef.current = 0;
      addLog("Session started.");
      initPlayback();
      return;
    }

    if (message.type === "text") {
      if (message.text) {
        addLog(`AI: ${message.text}`);
      }
      return;
    }

    if (message.type === "turn_complete") {
      addLog("AI finished speaking.");
      return;
    }

    if (message.type === "crisis_detected") {
      setCrisisVisible(true);
      addLog("Safety alert: crisis resources panel displayed.");
      return;
    }

    if (message.type === "session_summary") {
      setSummaryData(message.data ?? null);
      setCalmCardUrl(resolveCalmCardUrl(message.calm_card_url, activeWsUrlRef.current));
      addLog("Session summary received.");
      return;
    }

    if (message.type === "warning") {
      addLog(`Warning (${message.code}): ${message.message}`);
      return;
    }

    if (message.type === "error") {
      addLog(`Error (${message.code}): ${message.message}`);
      if (message.code === "gemini_model_unsupported") {
        addLog(
          "Configured live model is unsupported; set GEMINI_LIVE_MODEL=models/gemini-2.5-flash-native-audio-preview-12-2025 and restart.",
        );
      }
      if (message.code === "auth_failed" || message.code === "auth_missing") {
        shouldReconnectRef.current = false;
      }
    }
  };

  const connect = async () => {
    if (isConnecting || isConnected || wsRef.current?.readyState === WebSocket.OPEN) {
      return;
    }

    setIsConnecting(true);
    setSummaryData(null);
    setCalmCardUrl("");
    setCrisisVisible(false);
    const setupPayload = {
      type: "setup",
      system_instruction: styleInstruction,
      consent: memoryConsent,
    };

    if (AUTH_MODE === "local") {
      setupPayload.local_user_id = LOCAL_USER_ID;
      setStatus("Local auth");
      addLog(`Local auth mode enabled (user: ${LOCAL_USER_ID}).`);
    } else {
      setStatus("Authenticating");
      try {
        const auth = getFirebaseAuth();
        const credential = await signInAnonymously(auth);
        setupPayload.token = await credential.user.getIdToken();
        addLog("Firebase authentication successful.");
      } catch (error) {
        setIsConnecting(false);
        setStatus("Auth failed");
        addLog(`Authentication failed: ${error.message}`);
        return;
      }
    }

    setStatus("Connecting");
    let wsUrl = "";
    try {
      wsUrl = resolveWsUrl();
    } catch (error) {
      setIsConnecting(false);
      setStatus("Config error");
      addLog(error.message);
      return;
    }

    const ws = new WebSocket(wsUrl);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;
    activeWsUrlRef.current = wsUrl;

    ws.onopen = () => {
      setStatus("Connected to backend");
      addLog("WebSocket connected.");
      ws.send(JSON.stringify(setupPayload));
    };

    ws.onmessage = (event) => {
      if (typeof event.data === "string") {
        try {
          const parsed = JSON.parse(event.data);
          handleServerMessage(parsed);
        } catch {
          addLog("Received invalid JSON from server.");
        }
        return;
      }
      if (event.data instanceof ArrayBuffer) {
        if (event.data.byteLength > MAX_AUDIO_BYTES) {
          addLog("Received oversized audio chunk; ignoring.");
          return;
        }
        playAudioChunk(event.data);
      }
    };

    ws.onerror = () => {
      addLog("WebSocket error.");
    };

    ws.onclose = (event) => {
      setIsConnecting(false);
      setIsConnected(false);
      setStatus("Disconnected");
      activeWsUrlRef.current = "";
      setSeeModeEnabled(false);
      addLog(`WebSocket disconnected (code ${event.code}).`);
      void stopRecording(false);
      stopSeeMode();

      if (!shouldReconnectRef.current || event.code === 1008) {
        return;
      }
      if (reconnectAttemptsRef.current >= MAX_RECONNECT) {
        addLog("Reconnect limit reached.");
        return;
      }
      const delay = Math.min(1000 * 2 ** reconnectAttemptsRef.current, 30000);
      reconnectAttemptsRef.current += 1;
      addLog(
        `Reconnecting in ${delay / 1000}s (attempt ${reconnectAttemptsRef.current}/${MAX_RECONNECT}).`,
      );
      window.setTimeout(() => {
        if (!isConnectedRef.current && shouldReconnectRef.current) {
          void connect();
        }
      }, delay);
    };
  };

  const startRecording = async () => {
    if (!isConnected || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
      return;
    }

    try {
      wsRef.current.send(JSON.stringify({ type: "interrupt" }));
      await resetPlayback();

      const mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = mediaStream;

      const audioContext = new AudioContext({ sampleRate: 16000 });
      audioContextRef.current = audioContext;
      await audioContext.audioWorklet.addModule("/processor.js");

      const source = audioContext.createMediaStreamSource(mediaStream);
      const workletNode = new AudioWorkletNode(audioContext, "pcm-processor");
      workletNodeRef.current = workletNode;

      workletNode.port.onmessage = (event) => {
        if (
          wsRef.current?.readyState === WebSocket.OPEN &&
          isRecordingRef.current
        ) {
          wsRef.current.send(event.data);
        }
      };

      source.connect(workletNode);
      workletNode.connect(audioContext.destination);

      setIsRecording(true);
      lastInterimTranscriptRef.current = "";
      lastFinalTranscriptRef.current = "";
      startTranscriptStreaming();
      addLog("Recording started.");
    } catch (error) {
      addLog(`Microphone error: ${error.message}`);
    }
  };

  useEffect(() => {
    if (!seeModeEnabled || !isConnected) {
      stopSeeMode();
      return;
    }

    let cancelled = false;
    const startSeeMode = async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "environment" },
        });
        if (cancelled) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        cameraStreamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          await new Promise((resolve) => {
            videoRef.current.onloadedmetadata = resolve;
          });
        }
        if (!canvasRef.current || !videoRef.current) {
          return;
        }
        canvasRef.current.width = videoRef.current.videoWidth || 640;
        canvasRef.current.height = videoRef.current.videoHeight || 480;
        seeModeIntervalRef.current = window.setInterval(() => {
          if (wsRef.current?.readyState !== WebSocket.OPEN) {
            return;
          }
          const canvas = canvasRef.current;
          const video = videoRef.current;
          if (!canvas || !video) {
            return;
          }
          const context = canvas.getContext("2d");
          if (!context) {
            return;
          }
          context.drawImage(video, 0, 0, canvas.width, canvas.height);
          const frameBase64 = canvas.toDataURL("image/jpeg", 0.5).split(",")[1];
          wsRef.current.send(
            JSON.stringify({
              type: "image",
              data: frameBase64,
              mime_type: "image/jpeg",
            }),
          );
        }, 1000);
        addLog("See mode enabled.");
      } catch (error) {
        addLog(`See mode failed: ${error.message}`);
        setSeeModeEnabled(false);
      }
    };

    void startSeeMode();

    return () => {
      cancelled = true;
      stopSeeMode();
    };
  }, [seeModeEnabled, isConnected]);

  return (
    <main className="app-shell">
      <section className="app-header panel">
        <h1>AI Wellbeing Helper</h1>
        <p>Real-time voice companion with authenticated sessions and safety signaling.</p>
      </section>

      <section className="status-row panel">
        <span className={statusClass} />
        <div>
          <p className="label">Connection</p>
          <p className="value">{status}</p>
          {userId && <p className="minor">Signed in as {userId}</p>}
        </div>
      </section>

      <section className="panel settings">
        <label htmlFor="style-select">Response style</label>
        <select
          id="style-select"
          value={styleInstruction}
          onChange={(event) => setStyleInstruction(event.target.value)}
          disabled={isConnected || isConnecting}
        >
          {STYLE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>

        <label className="toggle">
          <input
            type="checkbox"
            checked={memoryConsent}
            onChange={(event) => setMemoryConsent(event.target.checked)}
            disabled={isConnected || isConnecting}
          />
          <span>Store preferences and session metadata (opt-in memory).</span>
        </label>
      </section>

      <section className="panel actions">
        <button
          className="button primary"
          onClick={() => {
            shouldReconnectRef.current = true;
            void connect();
          }}
          disabled={isConnecting || isConnected}
        >
          {isConnecting ? "Connecting..." : "Connect"}
        </button>

        <div className="record-buttons">
          <button
            className="button secondary"
            onClick={() => {
              void startRecording();
            }}
            disabled={!isConnected || isRecording}
          >
            Start Talking
          </button>
          <button
            className="button danger"
            onClick={() => {
              void stopRecording(true);
            }}
            disabled={!isConnected || !isRecording}
          >
            Stop
          </button>
        </div>
        {!speechTranscriptSupported && (
          <p className="minor">
            Live speech transcript is unavailable in this browser. Voice chat still works.
          </p>
        )}

        <label className="toggle">
          <input
            type="checkbox"
            checked={seeModeEnabled}
            onChange={(event) => setSeeModeEnabled(event.target.checked)}
            disabled={!isConnected}
          />
          <span>Enable See Mode (camera grounding context)</span>
        </label>

        <button
          className="button ghost"
          onClick={() => {
            if (wsRef.current?.readyState === WebSocket.OPEN) {
              wsRef.current.send(JSON.stringify({ type: "end_session" }));
              addLog("Ending session...");
            }
          }}
          disabled={!isConnected}
        >
          End Session and Generate Summary
        </button>
      </section>

      {crisisVisible && (
        <section className="panel crisis">
          <h2>Crisis Resources</h2>
          <p>
            If you are in immediate danger, call emergency services now. You are not
            alone.
          </p>
          <ul>
            <li>Police: 122</li>
            <li>Ambulance: 123</li>
            <li>Fire: 180</li>
          </ul>
        </section>
      )}

      {summaryData && (
        <section className="panel summary">
          <h2>Your Calm Plan Card</h2>
          <h3>Summary</h3>
          <ul>
            {(summaryData.summary_bullets ?? []).map((bullet) => (
              <li key={bullet}>{bullet}</li>
            ))}
          </ul>
          <h3>Calm Plan</h3>
          <ol>
            {(summaryData.calm_plan ?? []).map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ol>
          <p>
            <strong>Next Action:</strong> {summaryData.next_action}
          </p>
          {calmCardUrl && (
            <a href={calmCardUrl} target="_blank" rel="noreferrer">
              Open full calm card
            </a>
          )}
        </section>
      )}

      <section className="panel logs">
        <h2>Session Logs</h2>
        <div className="log-window">
          {logs.map((entry, index) => (
            <p key={`${entry}-${index}`}>{entry}</p>
          ))}
          <div ref={logsEndRef} />
        </div>
      </section>

      <video ref={videoRef} autoPlay playsInline className="hidden-media" />
      <canvas ref={canvasRef} className="hidden-media" />
    </main>
  );
}

const languages = window.APP_LANGUAGES || {};

const state = {
  language: null,
  recognition: null,
  isRecording: false,
};

const overlay = document.getElementById("languageOverlay");
const recordButton = document.getElementById("recordButton");
const sendButton = document.getElementById("sendButton");
const statusText = document.getElementById("statusText");
const recognizedText = document.getElementById("recognizedText");
const matchedTopic = document.getElementById("matchedTopic");
const answerText = document.getElementById("answerText");
const commandsList = document.getElementById("commandsList");
const currentLanguageLabel = document.getElementById("currentLanguageLabel");
const videoPlayer = document.getElementById("videoPlayer");
const videoPlaceholder = document.getElementById("videoPlaceholder");
const commandInput = document.getElementById("commandInput");

function setStatus(text) {
  statusText.textContent = text;
}

function renderCommands(languageKey) {
  commandsList.innerHTML = "";
  const commands = languages[languageKey]?.commands || [];
  for (const command of commands) {
    const div = document.createElement("div");
    div.className = "command-item";
    div.textContent = command;
    commandsList.appendChild(div);
  }
}

function setVideo(url) {
  if (!url) {
    videoPlayer.pause();
    videoPlayer.removeAttribute("src");
    videoPlayer.load();
    videoPlayer.style.display = "none";
    videoPlaceholder.style.display = "grid";
    return;
  }

  videoPlayer.src = url;
  videoPlayer.style.display = "block";
  videoPlaceholder.style.display = "none";
  videoPlayer.play().catch(() => {});
}

async function sendCommand(text) {
  const response = await fetch("/api/command", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, language: state.language }),
  });

  if (!response.ok) {
    throw new Error("Request failed.");
  }

  return response.json();
}

async function processCommand(text) {
  const trimmed = text.trim();
  if (!trimmed) {
    return;
  }

  recognizedText.textContent = trimmed;
  matchedTopic.textContent = "Processing...";
  answerText.textContent = "Processing...";
  setStatus("Processing.");
  recordButton.disabled = true;
  sendButton.disabled = true;

  try {
    const result = await sendCommand(trimmed);
    matchedTopic.textContent = result.matchedTopic || "No match";
    answerText.textContent = result.answer || "";
    setVideo(result.videoUrl);
    setStatus(languages[state.language].ready);
  } catch {
    matchedTopic.textContent = "Error";
    answerText.textContent = "The server could not process the command.";
    setVideo(null);
    setStatus("Request failed.");
  } finally {
    recordButton.disabled = !state.recognition;
    sendButton.disabled = false;
  }
}

function createRecognition(languageKey) {
  const Api = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Api) {
    setStatus("Browser speech recognition is not available here.");
    return null;
  }

  const recognition = new Api();
  recognition.lang = languages[languageKey].speechCode;
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;

  recognition.onstart = () => {
    state.isRecording = true;
    recordButton.textContent = "Listening...";
    recordButton.disabled = true;
    setStatus("Listening.");
  };

  recognition.onend = () => {
    state.isRecording = false;
    recordButton.textContent = "Record";
    recordButton.disabled = false;
    if (!recognizedText.textContent.trim()) {
      setStatus(languages[state.language].ready);
    }
  };

  recognition.onerror = () => {
    setStatus("Speech recognition failed. Try again.");
    state.isRecording = false;
    recordButton.textContent = "Record";
    recordButton.disabled = false;
  };

  recognition.onresult = async (event) => {
    const transcript = event.results?.[0]?.[0]?.transcript?.trim() || "";
    await processCommand(transcript);
  };

  return recognition;
}

function setLanguage(languageKey) {
  state.language = languageKey;
  state.recognition = createRecognition(languageKey);
  overlay.classList.add("hidden");
  recordButton.disabled = !state.recognition;
  sendButton.disabled = false;
  commandInput.disabled = false;
  currentLanguageLabel.textContent = `Language: ${languages[languageKey].label}`;
  recognizedText.textContent = "No speech captured yet.";
  matchedTopic.textContent = "No match yet.";
  answerText.textContent = "Waiting for input.";
  commandInput.value = "";
  setVideo(null);
  renderCommands(languageKey);
  setStatus(languages[languageKey].ready);
}

document.querySelectorAll(".language-button").forEach((button) => {
  button.addEventListener("click", () => setLanguage(button.dataset.language));
});

recordButton.addEventListener("click", () => {
  if (!state.recognition || state.isRecording) {
    return;
  }
  state.recognition.start();
});

sendButton.addEventListener("click", async () => {
  await processCommand(commandInput.value);
});

commandInput.addEventListener("keydown", async (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    await processCommand(commandInput.value);
  }
});

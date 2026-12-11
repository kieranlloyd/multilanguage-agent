# Multilingual voice agent: plan and phasing

Written 11 December 2026. The research and decisions behind this plan are in `../Voice Agents Resources/handovers/2026-12-11-multilingual-voice-agent.md`. Read `../DECISIONS.md` first for the standing rules.

- **Audience:** a demo and interest grabber for the Home Office and local government (Ross Parkman, 11 December). Functionality is king and Copilot Credit cost doesn't decide anything.
- **Scenario:** Kestrel Vale Council (fictional). Callers ask about council services in their own language.
- **Platform:** code-first. Voice Live for speech and the model, MAI Transcribe for speech to text, and Azure TTS voices. Phone calls arrive through ACS Call Automation and Teams Phone extensibility on our AudioCodes SBC and Direct Routing. Kie has the code written (Claude Code), and runs and tests it.
- **Language:** Python for everything, end to end.
  - **Why:**
    - Voice Live's Python SDK (`azure-ai-voicelive`) and quickstart are the most complete.
    - Laptop microphone audio is easy with `pyaudio`.
    - ACS Call Automation has a Python SDK and audio streaming samples.
  - **Override:** if you'd rather reuse the Node.js TPE code in `C:\_KML\Code\tpe-cc\`, decide before Phase 1 step 4, because the engine is shared by every later phase.

## How it fits together

```
                         ┌──────────────── Phase 1 ───────────────┐
Laptop mic + speakers ──►│ mic_client  ┐                          │
                         │             ├─► engine ◄──► Voice Live │ (one session per call)
Phone (Phase 2) ────────►│ acs_bridge  ┘     │                    │
  SBC > Teams > RA > ACS │                   ├─► tools: set_language, search_knowledge (AI Search)
  > Event Grid > webhook │                   │   + Phase 3: transfer_to_person, keypad
                         │                   └─► dashboard (transcript, English line, badge, timings)
                         └────────────────────────────────────────┘
```

**The key design choice is that the engine doesn't care where the audio comes from.** It takes PCM16 audio in, gives PCM16 audio out, and raises events. The laptop client and the phone bridge are just transports, so Phase 2 swaps the transport without touching the conversation logic.

## Phases

| Phase | Goal | Done when | Effort |
| --- | --- | --- | --- |
| **1. Laptop spike** | The engine, `set_language`, knowledge search and the dashboard, run from a laptop microphone with the Tamil tester | The voice-switch question is answered, and Tamil is scored in both model modes | 3 days, plus a 1 to 2 hour tester session |
| **2. Phone path** | Calls reach the engine through Teams Phone extensibility and ACS Call Automation | Softphone and real mobile calls work end to end, including barge-in | 2 to 3 days |
| **3. Handoff and safety nets** | Transfer to a person by language, with a summary card; keypad fallback; greeting with AI disclosure; clean hang-up | An out-of-scope Tamil request reaches the Tamil test queue with a card posted first | 2 days |
| **4. Tamil phone head-to-head and tuning** | A blind, scored comparison of cascaded and realtime over real calls, then tuning | The pipeline choice is made on evidence, and time to first audio is known | 1 day, plus a tester session |
| **5. Breadth and demo polish** | 4 or 5 rehearsed showcase languages, a UK Punjabi or Urdu tester, the presenter pack, the residency story and a backup video | A full dry run is recorded | 2 days |

Phases 1 and 2 give a working phone demo on their own. Phases 3 to 5 make it presentable.

### Phase 1. Laptop spike

How-to: `phase-1-how-to.md`.

- **Azure:**
  - a Foundry resource in Sweden Central, with the Cognitive Services User role;
  - a `gpt-4.1-mini` deployment for the dashboard's English line;
  - Azure AI Search with a small Kestrel Vale knowledge index.
- **Code (`spike/`):**
  - the engine (Voice Live session, the language table, tool dispatch, timings);
  - the `set_language` and `search_knowledge` tools;
  - the laptop mic client;
  - the dashboard (FastAPI with WebSockets and one HTML page);
  - a JSONL log per turn.
- **Two model modes, chosen per run:**
  - **cascaded:** `gpt-4.1` with `mai-transcribe` and `en-US-AvaMultilingualNeural`;
  - **realtime:** `gpt-realtime`.
- **Tests:**
  - spike test 1, the voice switch mid-session;
  - an English smoke test;
  - the Tamil tester session in both modes.
- **Done when:**
  - we know whether `session.update` changes an Azure voice mid-session;
  - the Tamil tester has scored both modes on the same questions;
  - the dashboard shows the transcript in Tamil script plus English, the language badge and the time to first audio for every turn.

### Phase 2. Phone path

- **Teams side** (reuse the lab pattern from `../Voice Agents Resources/handovers/2026-10-04-ai-agents-direct-dial-research.md`, route B):
  - an app registration and Azure Bot;
  - a resource account with the Phone Extensibility application ID, linked to an ACS resource and synced;
  - a spare number (+442037726896);
  - ACS server consent.
- **ACS:** the resource in a data location that matches the Teams tenant, and an Event Grid subscription for `Microsoft.Communication.IncomingCall` to our webhook.
- **`acs_bridge`:**
  - answer the call with bidirectional media streaming (PCM 24 kHz mono, matching Voice Live);
  - pipe audio both ways between ACS and the engine;
  - send `StopAudio` to ACS on barge-in;
  - hang up when the engine asks.
- **Hosting:** a Dev Tunnel for first tests, then Azure Container Apps or App Service with WebSockets enabled, in Sweden Central.
- **Model per call:** choose cascaded or realtime per dialled number or by setting, ready for Phase 4.
- **Done when:**
  - a softphone persona and a real mobile both reach the agent and hold a Tamil and an English conversation;
  - barge-in stops the agent's audio;
  - the dashboard shows phone calls live.

### Phase 3. Handoff and safety nets

- **`transfer_to_person` tool:**
  - Call Automation transfer to a Teams user, or to a call queue's resource account, chosen by language: a Tamil test queue and a general queue;
  - the agent tells the caller in their language that it's connecting them.
- **Summary card:** posted to the receiving Teams channel (Workflows webhook) just before the transfer, with the caller's language, a short English summary and the questions asked. This closes the cold-transfer gap.
- **Keypad fallback:** "press 0 for a person" through Call Automation DTMF recognition.
- **Opening greeting:**
  - short;
  - says it's an AI assistant and that calls may be recorded;
  - invites the caller to speak in their own language.
  - Agree the wording with Ross.
- **End of call:** the farewell plays to the end, then the call hangs up.
- **Done when:**
  - a Tamil caller asking something out of scope lands on the Tamil test queue, and the card arrives first;
  - pressing 0 reaches a person;
  - the farewell is never cut off.

### Phase 4. Tamil phone head-to-head and tuning

- **The test:** the blind 12-turn script in 4 scenarios from the handover's test plan, over real mobile calls only, alternating the pipelines.
- **Measures:**
  - time to first audio from the dashboard log;
  - a 1 to 5 score per turn for understanding, accuracy against the source, naturalness of the Tamil script and speech, and pacing.
- **Tuning:**
  - `silence_duration_ms` per language;
  - the `phrase_list` (Kestrel Vale terms);
  - the knowledge result count;
  - `max_response_output_tokens`;
  - the interim response wording (cascaded only).
- **Done when:** the default pipeline is chosen and logged in `DECISIONS.md` with the scores.

### Phase 5. Breadth and demo polish

- **Showcase languages:** rehearse 4 or 5, led by Tamil. Candidates are Hindi, Urdu, Polish and Arabic (all spoken by the multilingual voice), and Punjabi only if a UK speaker has tested it.
- **Punjabi:** find a UK Punjabi or Urdu speaker. Gurmukhi Punjabi versus Mirpuri or Pothohari callers matters here.
- **Presenter pack:**
  - the story, about 60 languages understood;
  - the residency talking points (Global processing in UK South, the EU data zone option, the DPIA for production);
  - the known limits.
- **Backup:** a recorded video of a good run, in case the live demo fails.
- **Done when:** a full dry run with Ross is recorded and the presenter pack is in this folder.

## Risks to watch

- **Voice switching:** Learn says the voice can't change once it's been used for audio in a session. Phase 1 spike test 1 settles this. The fallback is a fresh session with the conversation replayed into it.
- **Phone audio** at 8 kHz will score lower than the laptop. Only phone results count in Phase 4.
- **Romanised output:** the model may answer in romanised Tamil or Punjabi, or drift into English when the knowledge is in English. Instruct against it and check every turn.
- **Residency:** everything is Global processing in UK South. Sweden Central gives EU data zone for transcription. This needs a clear answer for the Home Office.
- **ACS scope:** after the ACS telephony retirement, Call Automation covers Teams interop scenarios only. Ours is one of them.

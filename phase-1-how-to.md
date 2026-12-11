# Phase 1 how-to: laptop spike

Part of `plan.md`. Written 11 December 2026.

**At the end of this phase,** you can speak into the laptop in Tamil (or English, Hindi, Urdu, Punjabi and others), and the agent:
- answers in that language from Kestrel Vale Council knowledge;
- switches to a native voice when it recognises the language;
- shows the conversation live on a dashboard.

Two questions are answered by the end:
1. Can `session.update` change an Azure voice mid-session?
2. How do the cascaded and realtime modes compare in Tamil, with a native speaker?

No telephony yet. That's Phase 2.

**Effort:** about three days plus one tester session.
- Day 1: steps 1 to 3 (Azure and knowledge).
- Day 2: step 4 (code) and step 5 (smoke test).
- Day 3: step 6 (voice-switch test) and step 7 (Tamil session).

**Nothing here has been tested yet.** Where a step relies on Learn rather than on something we've done, it says so.

---

## 0. Before you start

| Item | Notes |
| --- | --- |
| Azure subscription | Owner on a new resource group: you need to create resources, deploy models and assign roles |
| Python 3.11 or later | 3.10 is the documented minimum for `azure-ai-voicelive` |
| Azure CLI | For keyless sign-in (`az login`) |
| VS Code and Claude Code | Claude Code writes the code from the brief in step 4 |
| A USB headset | Not laptop speakers: the agent hears itself through the speakers and interrupts itself |
| The Tamil tester | Book a 60 to 90 minute slot for step 7, on day 3 or later |
| Knowledge source | `../Kestrel Vale Council/website-static/` (bins, services, contact, news pages). Fictional content only |

---

## 1. Azure resources

### 1a. Resource group and Foundry resource

1. Azure portal > **Resource groups** > Create, named `rg-mlva-lab`, in **Sweden Central**.
2. Create a **Microsoft Foundry** resource (the multi-service AI resource) in the same group and region, named `mlva-foundry`.

**Why Sweden Central, not UK South** (from *Supported regions for Azure Speech*, Voice Live tab):

| | UK South | Sweden Central |
| --- | --- | --- |
| `mai-transcribe-2` | Global | **Data zone (EU)** |
| `mai-transcribe-2-streaming` (preview) | Not available | Available (Global) |
| HD voices | Global | Regional |
| `gpt-4.1` | Global | Regional |
| `gpt-realtime` | Global | Global |

Sweden Central gives us more of the pipeline inside the EU and keeps the streaming transcription option open. The Voice Test Harness design already uses Sweden Central too.

3. From the resource's **Keys and Endpoint** page, note the **endpoint**, for example `https://mlva-foundry.services.ai.azure.com/`.

### 1b. Role for keyless sign-in

On `mlva-foundry` > **Access control (IAM)** > Add role assignment, give your account **Cognitive Services User**.

The Voice Live quickstart uses this role for Entra ID sign-in. Don't use the API key, even in the lab.

### 1c. Deploy two small models (embeddings and translation)

Voice Live's own models are fully managed and need no deployment. We deploy two small models for our own code:

| Deployment name | Model | Used for |
| --- | --- | --- |
| `text-embedding-3-small` | text-embedding-3-small | Turning the knowledge chunks and each caller question into vectors for search (step 2b and `search_knowledge`) |
| `gpt-4.1-mini` | gpt-4.1-mini | The dashboard's English translation line |

**Permissions:** to create deployments you need **Cognitive Services Contributor** (or Owner) on `mlva-foundry`. To call them from code, also give yourself **Cognitive Services OpenAI User** on `mlva-foundry`.

**In the Foundry portal** (*Deploy Microsoft Foundry Models in the Foundry portal*):
1. Sign in at **ai.azure.com** with the **New Foundry** toggle **on**, and open the project on `mlva-foundry`.
2. Go to **Build** > **Catalog** > **Model Catalog**, and search for **text-embedding-3-small**.
3. Select **Deploy** > **Custom settings**.
4. Set:
   - **Deployment name:** `text-embedding-3-small` (the code uses this name);
   - **Deployment type:** **Global Standard**. It has the lowest price and the widest availability. If you want embeddings processed inside the EU, choose **Data Zone Standard** if it's offered; the price difference is negligible at our volume.
5. Select **Deploy**, and wait for the deployment list to show **Succeeded**.
6. Repeat for **gpt-4.1-mini**, with the deployment name `gpt-4.1-mini`.

**Or with the Azure CLI** (from the same quickstart):

```powershell
# Check the model version and deployment types available in Sweden Central
az cognitiveservices model list --location swedencentral --query "[?model.name=='text-embedding-3-small'].{version:model.version,skus:join(',',model.skus[].name)}" --output table

# Deploy it (use the version from the list above)
az cognitiveservices account deployment create --name mlva-foundry --resource-group rg-mlva-lab --deployment-name text-embedding-3-small --model-name text-embedding-3-small --model-version "<version>" --model-format OpenAI --sku-name GlobalStandard --sku-capacity 10
```

`DeploymentModelNotSupported` means that model, version or type isn't available in the region. Pick another combination from the list.

**Note the Azure OpenAI endpoint** from `mlva-foundry` > Keys and Endpoint (it looks like `https://mlva-foundry.openai.azure.com/`). Both the index script and `search_knowledge` use it.

**Cost:** pay per token only. Embedding a dozen short files and a few hundred test questions costs pennies.

### 1d. Quick check in the playground (optional, 10 minutes)

1. Foundry portal > the Voice Live playground (Speech playground).
2. Pick `gpt-4.1` and the voice `en-US-AvaMultilingualNeural`.
3. Say a sentence in English, then ask it to reply in Tamil.

This proves the resource works before any code is written. If you can't speak Tamil yourself, type a Tamil sentence in the text box instead.

---

## 2. Knowledge index

### 2a. Prepare the content

- **Make 8 to 12 markdown files** in `knowledge/`, one topic each, from the Kestrel Vale static site plus a few short invented pages, all fictional:
  - bin collections (days by area, missed bin, bulky waste);
  - council tax (bands, paying, discounts);
  - Blue Badge;
  - housing repairs (emergency or not, how to report);
  - register office (births, deaths, ceremonies);
  - opening hours and contact;
  - libraries.
- **Write them in English.** Testing answers in Tamil from English knowledge is part of the point.
- **Keep each one short,** about 200 to 500 words. Short chunks make short spoken answers.
- **Use drama-range or `.example` details only,** for example phone numbers in the 01632 960xxx range.

Claude Code can do the conversion from the HTML pages. Ask it for plain markdown, one topic per file, nothing invented beyond the list above.

### 2b. Azure AI Search, Free tier, index built from code

**Why this way:**
- **The Free tier costs nothing.** Basic is about $65 to $70 a month, billed while it exists.
- **Free can't use the portal's import wizard,** because the wizard needs a managed identity and Free doesn't have one.
- **So a small script builds the index instead,** using the embedding model from step 1c. No storage account is needed.

**Limits to know** (*Choose a pricing model and service tier*; *Service limits*):
- **50 MB of storage.** Ours is far smaller.
- **One Free service per subscription.** If you already have one, reuse it and give it a new index.
- **It runs on shared infrastructure,** so lookup times vary.
- **It can be deleted** after a long period of inactivity. That doesn't matter, because the script rebuilds the index in a minute.
- **Semantic ranking:** Learn's pages disagree on whether it works on Free. We don't rely on it.

**1. Create the service**
- Azure portal > Create **Azure AI Search** in `rg-mlva-lab`, Sweden Central, named `mlva-search`, **Pricing tier: Free**.

**2. Turn on keyless access** (*Enable or disable role-based access control*, which says it works on any tier, including Free)
- `mlva-search` > Settings > **Keys** > choose **Role-based access control**.
- `mlva-search` > **Access control (IAM)** > give yourself **Search Service Contributor** and **Search Index Data Contributor** (to build the index), plus **Search Index Data Reader** (to query it).
- Allow 5 to 10 minutes for the roles to take effect. Until then the portal says you don't have access.

**3. The index script** (`spike/build_index.py`, a brief for Claude Code)
- **Reads** every `knowledge/*.md` file from step 2a.
- **Chunks:**
  - one chunk per `##` section;
  - if a section is over about 1,500 characters, split it at paragraph breaks with about 200 characters of overlap;
  - the file's `#` heading is the title.
- **Embeds** each chunk with the `text-embedding-3-small` deployment:
  - use the `openai` package's `AzureOpenAI` client, with the endpoint from step 1c and a token provider from `azure-identity` (`get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")`);
  - vectors are 1,536 dimensions.
- **Deletes and recreates** the index `kvc-knowledge`, using `SearchIndexClient` with `DefaultAzureCredential`. Fields:
  - `id`: the key, made from the file name and chunk number;
  - `title`: searchable;
  - `chunk`: searchable, with the `en.microsoft` analyser;
  - `source_file`: filterable and retrievable;
  - `text_vector`: `Collection(Edm.Single)`, 1,536 dimensions, with an HNSW vector profile.
  - **Optional:** a semantic configuration named `kvc-semantic` (title `title`, content `chunk`), created only if `--semantic` is passed.
- **Uploads** the chunks with `SearchClient.upload_documents`.
- **Self-tests:**
  - prints the chunk count;
  - runs a hybrid test query, "How do I report a missed bin?", and prints the top 3 titles.
- **Reruns cleanly:** run it again whenever the knowledge files change.

**4. Run and check**

```powershell
cd spike
python build_index.py
```

It's working if:
- the chunk count is about 60 with the current 10 files (one chunk per `##` section, the largest about 1,000 characters). Small, single-topic chunks suit short spoken answers, so this is expected;
- the bins file is first for the test query.

In the portal, `mlva-search` > **Indexes** > `kvc-knowledge` shows the document count, and **Search explorer** works for keyword checks.

**If it fails:**

| Error | Likely cause |
| --- | --- |
| 403 from Search | The roles haven't taken effect yet, or the Keys page is still set to API keys |
| 401 or 403 from the embedding call | **Cognitive Services OpenAI User** is missing on `mlva-foundry` |
| Deployment not found | The deployment name doesn't match step 1c |

**Moving to Basic later:** if the Phase 1 dashboard shows knowledge lookups adding noticeable delay, create a Basic service for the weeks around the demo, point `.env` at it, rerun the script, and delete it afterwards.

Nothing in this step has been tested in our lab yet.

---

## 3. Project folder and configuration

```text
Multilingual Voice Agent/
  spike/
    .env                 # not committed
    requirements.txt
    languages.py         # the language table
    instructions.md      # the system instructions
    engine.py            # Voice Live session, tool dispatch, timings, events
    tools.py             # set_language, search_knowledge
    build_index.py       # builds the kvc-knowledge index (step 2b)
    mic_client.py        # laptop transport (pyaudio)
    dashboard/
      server.py          # FastAPI + WebSocket push
      index.html         # single page
    logs/                # one JSONL file per session
  knowledge/             # the markdown from step 2a
```

`.env`:

```text
AZURE_VOICELIVE_ENDPOINT=https://mlva-foundry.services.ai.azure.com/
AZURE_VOICELIVE_API_VERSION=2026-07-15
MODE=cascaded                   # cascaded | realtime
CASCADED_MODEL=gpt-4.1
REALTIME_MODEL=gpt-realtime
START_VOICE=en-US-AvaMultilingualNeural
SEARCH_ENDPOINT=https://mlva-search.search.windows.net
SEARCH_INDEX=kvc-knowledge
SEARCH_SEMANTIC_CONFIG=          # leave empty on the Free tier
AOAI_ENDPOINT=https://mlva-foundry.openai.azure.com/
EMBEDDING_DEPLOYMENT=text-embedding-3-small
TRANSLATE_DEPLOYMENT=gpt-4.1-mini
```

`requirements.txt` (the quickstart's packages plus our extras):

```text
azure-ai-voicelive[aiohttp]
pyaudio
python-dotenv
azure-identity
azure-search-documents
openai
fastapi
uvicorn[standard]
```

On Windows, if `pyaudio` won't install, try `pip install pipwin` then `pipwin install pyaudio`, or a Python version that has a prebuilt wheel.

---

## 4. The code (brief for Claude Code)

Give Claude Code this section, `plan.md`, and the Voice Live Python quickstart (*Quickstart: Create a Voice Live real-time voice agent*, Python tab) as the starting pattern.

### 4a. Engine (`engine.py`)

- **Transport-agnostic:**
  - `engine.feed_audio(pcm16_bytes)` takes audio in;
  - an `on_audio(pcm16_bytes)` callback sends audio out;
  - an `on_barge_in()` callback tells the transport to stop playback;
  - an `on_event(dict)` callback feeds the dashboard.
  - **The engine must not import pyaudio.** Phase 2 replaces the mic client with the ACS bridge.
- **Session:**
  - **Connection:** connect with `DefaultAzureCredential`, the endpoint, the API version and the model chosen by `MODE`.
  - **Audio format:** PCM16, 24 kHz mono, in and out.
- **Session configuration, cascaded:**
  - `instructions` from `instructions.md`;
  - `voice = AzureStandardVoice(name=START_VOICE)`;
  - input transcription model `mai-transcribe`, with no `language`, so it auto-detects;
  - `turn_detection = server_vad` (threshold 0.5, prefix padding 300 ms, silence 700 ms);
  - noise suppression and echo cancellation as in the quickstart;
  - tools: `set_language` and `search_knowledge`;
  - an interim response, `llm_interim_response`, on the `tool` and `latency` triggers at 1,200 ms, so fillers are in the caller's language;
  - `max_response_output_tokens` around 300.
- **Session configuration, realtime:**
  - the same, but the model is `gpt-realtime` and the voice is a realtime voice;
  - keep `mai-transcribe` input transcription so the dashboard still gets caller text;
  - no interim response, because realtime models don't support it in model mode.
  - **Check** whether the SDK accepts an Azure voice with `gpt-realtime`. If it does, also try `set_language` in this mode.
- **Events to handle:**
  - `input_audio_buffer.speech_started`: call `on_barge_in()` and stop local playback;
  - `input_audio_buffer.speech_stopped`: record `t_stop`;
  - the first `response.audio.delta` after `t_stop`: record time to first audio (`ttfa_ms`), and pass the audio on;
  - `conversation.item.input_audio_transcription.completed`: caller text for the dashboard;
  - `response.audio_transcript.done`: agent text for the dashboard;
  - `response.function_call_arguments.done`: dispatch the tool, then return a `function_call_output` item and `response.create`;
  - `error`: log it and show it on the dashboard.
  - **Event names:** these are from the Voice Live API reference. The newer Foundry voice-agent protocol renames some of them (`response.output_audio.delta` and others). Use whatever the installed SDK's `ServerEventType` enum has.
- **Logging:** one JSONL line per turn: timestamp, mode, language, voice, caller text, agent text, `ttfa_ms`, tools called, and knowledge hits (file names).

### 4b. Language table (`languages.py`)

Voices are from *Language and voice support for Azure Speech*, checked 11 December 2026.

| Code | Language | Native voice | Multilingual voice speaks it? | Turn detection |
| --- | --- | --- | --- | --- |
| `en-GB` | English | `en-GB-SoniaNeural` | Yes | `azure_semantic_vad_multilingual` |
| `ta-IN` | Tamil | `ta-IN-PallaviNeural` | Yes | `server_vad`, 800 ms |
| `hi-IN` | Hindi | `hi-IN-SwaraNeural` | Yes | `azure_semantic_vad_multilingual` |
| `ur-PK` | Urdu | `ur-PK-UzmaNeural` | Yes | `server_vad`, 800 ms |
| `pa-IN` | Punjabi (Gurmukhi) | `pa-IN-VaaniNeural` | **No** | `server_vad`, 800 ms |
| `gu-IN` | Gujarati | `gu-IN-DhwaniNeural` | **No** | `server_vad`, 800 ms |
| `bn-IN` | Bengali | `bn-IN-TanishaaNeural` | Yes | `server_vad`, 800 ms |
| `pl-PL` | Polish | `pl-PL-AgnieszkaNeural` | Yes | `server_vad`, 700 ms |

A row can also carry a `phrase_list` (step 7 adds Kestrel Vale terms) and an optional transcription language hint. Leave the hint empty for now.

### 4c. Tools (`tools.py`)

**`set_language`**
- **Description for the model:** "Call this as soon as you know which language the caller is speaking, and again if they change language. Use the BCP-47 code."
- **Parameter:** `language`, an enum of the table's codes.
- **Our code:**
  1. looks the code up in the table;
  2. sends `session.update` with that row's `voice` and `turn_detection`;
  3. emits a `language` event to the dashboard;
  4. returns `{"ok": true, "language": "<code>", "voice": "<name>"}`, or `{"ok": false, "reason": ...}` if the update errors.
  - **Log the `session.updated` reply in full.** It's the evidence for spike test 1.

**`search_knowledge`**
- **Description for the model:** "Search Kestrel Vale Council's information before answering any question about council services. Search in English."
- **Parameter:** `query`, a string in English. The model translates the caller's question first.
- **Our code:** embeds the English query with the `text-embedding-3-small` deployment (the same client as `build_index.py`), then runs a hybrid query with `SearchClient` and `DefaultAzureCredential`: `search_text` plus a `VectorizedQuery` on `text_vector` with `k_nearest_neighbors=3`. If `SEARCH_SEMANTIC_CONFIG` is set, it adds `query_type=semantic`. It takes the top 3 results and returns `chunk`, `title` and `source_file`, or `{"results": []}` if nothing relevant comes back. **Log the embedding and search times separately,** so the dashboard shows what the lookup adds to each turn.

### 4d. Instructions (`instructions.md`)

Keep it short. Starting text:

```text
You are the Kestrel Vale Council assistant on a phone line. Kestrel Vale is a fictional council used for demonstrations.
Callers may speak any language. As soon as you know the caller's language, call set_language. Then always reply in that language, written in its native script (for example Tamil script, Gurmukhi, Urdu in Nastaliq). Never use romanised or transliterated text, and never switch to English unless the caller does.
Before answering any question about council services, call search_knowledge with an English query. Answer only from what it returns. If it returns nothing relevant, say you don't have that information and offer to connect the caller to a person.
Keep replies short: one or two sentences, one fact at a time. Read numbers in small groups. Never read out web or email addresses.
```

The first line keeps the fictional framing honest on recordings.

### 4e. Mic client (`mic_client.py`)

- Copy the quickstart's pyaudio pattern:
  - 24 kHz mono capture into `engine.feed_audio`;
  - playback from `on_audio`;
  - `on_barge_in` clears the playback queue.
- **Arguments:** `--mode cascaded|realtime` and `--voice` override the `.env` values.

### 4f. Dashboard (`dashboard/`)

- **`server.py`:** FastAPI with one WebSocket route. The engine's `on_event` pushes JSON to it.
- **`index.html`:** one page, no build step. It shows:
  - a **turn list:**
    - caller text in its own script, with an English line underneath;
    - agent text in its own script, with an English line underneath;
    - the time to first audio for that turn, coloured green under 1.5 s, amber to 3 s, red above;
    - the knowledge files used.
  - a **language badge** that changes when `set_language` fires, with the voice name;
  - a **header:** mode (cascaded or realtime), model, session time, average and worst time to first audio.
- **The English line:** a separate call to the `gpt-4.1-mini` deployment ("translate to English, plain, no commentary"). Run it as a background task after the text arrives, so it can never delay the spoken reply. Show "translating..." until it lands.
- **Fonts:** use a system font stack that renders Tamil, Gurmukhi and Urdu (Nirmala UI on Windows covers Indic scripts, and Segoe UI covers Urdu). Check in the browser before the tester session.

---

## 5. Smoke test (English, by you)

Run `python mic_client.py --mode cascaded` with the dashboard open, and work through these:

| # | Say | Expect |
| --- | --- | --- |
| S1 | "Hello, when is my bin day?" | `set_language(en-GB)`, a search, an answer from the bins page, and a turn on the dashboard with a time to first audio |
| S2 | Talk over the agent mid-answer | Playback stops at once |
| S3 | "What's the capital of France?" | It declines and offers a person. It doesn't answer from general knowledge |
| S4 | A Polish or Hindi sentence, if you can | `set_language` fires, the badge changes, and the reply is in that language |

Then run `--mode realtime` and repeat S1 to S3.

**Fix anything that fails before step 6.** Most likely: event names that differ from the SDK enum, the audio format, or the role assignments.

---

## 6. Spike test 1: voice switch mid-session

This is the question the plan depends on. **In cascaded mode:**

1. Start a session (it begins with `en-US-AvaMultilingualNeural`).
2. Have one full English exchange, so the voice has been used for audio.
3. Trigger `set_language("pa-IN")`, for example by saying "please answer in Punjabi" or by typing a Punjabi sentence through a test hook.
4. Ask another question.

| Result | Meaning | Next |
| --- | --- | --- |
| The next reply plays in `pa-IN-VaaniNeural`, and `session.updated` shows the new voice | **Pass.** The design works as planned | Carry on |
| `session.update` returns an error about the voice, or the old voice keeps playing | The "voice can't be changed once used" rule applies to Azure voices too | Build the fallback: close the session, open a new one with the right voice, and replay the conversation items (`conversation.item.create` for each earlier turn), then continue. Measure the gap |
| The reply is silent | The Punjabi text went to a voice that can't speak it | Check the `session.updated` payload and the voice name |

**Repeat in realtime mode** if step 4a found that `gpt-realtime` accepts an Azure voice.

**Record the result** in `HANDOFF.md` and add a dated line to `../DECISIONS.md` the same day.

---

## 7. Tamil tester session

**Set-up:**
- a headset, a quiet room, and the dashboard on a second screen facing you, not the tester;
- add a few Kestrel Vale terms to the `ta-IN` `phrase_list` first: "Kestrel Vale", "council tax", "Blue Badge", "bin".

**Script (10 prompts, asked in Tamil, the same in both modes).** Let the tester phrase them naturally.

| # | Scenario | Prompt (gist) |
| --- | --- | --- |
| 1 | Cold start, short | "Bin day?" |
| 2 | Cold start, full | "When is the bin collected on my street?" (they give an invented street) |
| 3 | Knowledge | "How do I report a missed bin?" |
| 4 | Knowledge | "Can I pay council tax monthly?" |
| 5 | Knowledge | "How do I apply for a Blue Badge?" |
| 6 | Mixed language | A Tamil sentence with "council tax" and a postcode in English |
| 7 | Follow-up | "And what are your opening hours?" |
| 8 | Barge-in | Interrupt the agent mid-answer with a new question |
| 9 | Out of scope | Something the knowledge doesn't cover (it should decline and offer a person) |
| 10 | Switch | Start in Tamil, then switch to English for one question, then back |

**Order:** run the script in one mode, take a short break, then the other mode. Don't tell the tester which mode is which. Alternate which mode goes first if you run it twice.

**The tester scores each turn from 1 to 5** on:
- **Understood me:** did it get the question?
- **Correct:** was the answer right? Check it against the knowledge file yourself.
- **Natural Tamil:** both the script on screen afterwards and the speech.
- **Pace:** did the wait feel OK?

**Record in `phase-1-results.md`:**

| Mode | # | Understood | Correct | Natural | Pace | TTFA ms | Notes (romanised? English drift? wrong voice?) |
| --- | --- | --- | --- | --- | --- | --- | --- |

**After the session,** export the JSONL logs. Show the tester the dashboard transcript and ask whether the Tamil script is correct and natural. That's the check for romanised output and English drift.

---

## 8. Close out Phase 1

1. **`phase-1-results.md`:** the scores, the averages per mode, and time to first audio (average and worst).
2. **`HANDOFF.md`:** the voice-switch result, which mode is ahead in Tamil and why, and lessons learned (SDK event names, audio quirks, prompt changes).
3. **`../DECISIONS.md`:** dated entries for the voice-switch result and the provisional pipeline choice. Phase 4 confirms the choice over the phone.
4. **Phase 2 readiness check:** the engine has no pyaudio import, and all audio goes through `feed_audio` and `on_audio`.

**Phase 1 is done when:**
- the voice-switch question is answered and logged;
- both modes are scored by the Tamil tester on the same 10 prompts;
- the dashboard shows Tamil script, English, the language badge and time to first audio for every turn.

## Sources

- *Quickstart: Create a Voice Live real-time voice agent* (Python): learn.microsoft.com/azure/ai-services/speech-service/voice-live-quickstart
- *Voice Live API reference* (2026-07-15): learn.microsoft.com/azure/ai-services/speech-service/voice-live-api-reference-2026-07-15
- *Voice Live API supported languages*: learn.microsoft.com/azure/ai-services/speech-service/voice-live-language-support
- *Supported regions for Azure Speech* (Voice Live tab): learn.microsoft.com/azure/ai-services/speech-service/regions
- *Improve tool calling and latency wait times*: learn.microsoft.com/azure/ai-services/speech-service/how-to-voice-live-interim-response
- *Language and voice support for Azure Speech*: learn.microsoft.com/azure/ai-services/speech-service/language-support
- *Customize voice and sound with SSML* (multilingual voice languages): learn.microsoft.com/azure/ai-services/speech-service/speech-synthesis-markup-voice

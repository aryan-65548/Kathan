# Kathan: architecture

This describes the target design. [plan.md](plan.md) tracks what is built.

## System overview

```mermaid
flowchart TB
    elder(["Grandparent"])
    family(["Family"])

    subgraph client["React app"]
        callUI["Call screen"]
        storyUI["Story page and archive"]
    end

    phone["Phone call (optional)"]

    subgraph docker["Docker Compose"]
        gate["FastAPI<br/>Passcode check"]
        engine["Conversation engine<br/>Consent, topics, stop"]
        stories["Story API<br/>Stories, family questions"]
        queue[["Redis queue"]]
        worker["RQ worker<br/>Builds the story"]
        store[("SQLite + audio folder")]
    end

    subgraph live["Sarvam AI: during the call"]
        stt["Saaras v4<br/>Speech to text"]
        chat["105B Conversations<br/>Next question"]
        tts["Bulbul v4 Flash<br/>Text to speech"]
        stt --> chat --> tts
    end

    subgraph after["Sarvam AI: after the call"]
        trans["Mayura or<br/>Sarvam-Translate"]
        llm["Sarvam 105B<br/>Summary, title, quote"]
        trans --> llm
    end

    elder <--> callUI
    elder <-.-> phone
    family <--> storyUI
    callUI <--> gate
    phone <-.-> gate
    storyUI <--> gate
    gate <--> engine
    gate <--> stories

    engine <-->|"each turn"| live
    engine -->|"call ends"| queue
    engine <-->|"audio, transcript"| store
    stories <--> store
    queue --> worker
    worker <-->|"translate, summarise"| after
    worker <-->|"save each step"| store
```

## One turn of the call

```mermaid
sequenceDiagram
    participant E as Grandparent
    participant R as React
    participant F as FastAPI
    participant S as Sarvam AI
    participant D as Storage

    E->>R: Speaks, then taps Done
    R->>F: Sends the recording
    F->>D: Saves the original audio
    F->>F: Converts and splits with ffmpeg
    F->>S: Saaras v4, speech to text
    S-->>F: Transcript
    F->>D: Saves the transcript
    F->>S: 105B Conversations, next question
    S-->>F: Question text
    F->>S: Bulbul v4 Flash, text to speech
    S-->>F: Question audio
    F->>D: Saves the question
    F-->>R: Question text and audio link
    R-->>E: Plays the question
```

## Call states

```mermaid
stateDiagram-v2
    [*] --> Created
    Created --> Active: Taps Yes
    Created --> Declined: Taps No
    Active --> Active: Next turn
    Active --> Processing: Stop or time limit
    Processing --> Ready: Story built
    Processing --> Failed: Retries used up
    Failed --> Processing: Try again
    Ready --> [*]
    Declined --> [*]
```

## Folder structure

```text
kathan/
├── README.md
├── plan.md
├── architecture.md
├── prompt.md
├── docker-compose.yml
├── Dockerfile
├── render.yaml                 # one-container setup for Render
├── .env.example
├── backend/
│   ├── requirements.txt
│   ├── start-all.sh            # app, worker and Redis together
│   ├── app/
│   │   ├── main.py             # routes and startup
│   │   ├── config.py           # settings from .env
│   │   ├── auth.py             # passcode and session cookie
│   │   ├── db.py               # SQLite connection and tables
│   │   ├── audio.py            # save, convert, split
│   │   ├── sarvam_client.py    # the only file that calls Sarvam
│   │   ├── conversation.py     # call states and next-turn logic
│   │   ├── story.py            # after-call steps
│   │   ├── archive.py          # list, open and delete stories
│   │   ├── worker.py           # RQ jobs
│   │   └── prompts/            # interviewer and story prompts
│   └── tests/
├── frontend/
│   └── src/
│       ├── pages/              # Setup, Call, Story, Archive
│       ├── components/
│       ├── hooks/useRecorder.js
│       └── api.js
└── data/                       # database and audio, never committed
```

## Data model

| Table | Main columns |
|---|---|
| `elders` | `id`, `name`, `address_as`, `language_code`, `created_at` |
| `calls` | `id`, `elder_id`, `family_name`, `status`, `topics`, `recipients`, `consented_at`, `started_at`, `ended_at` |
| `turns` | `id`, `call_id`, `position`, `speaker`, `text`, `audio_path`, `created_at` |
| `stories` | `id`, `call_id`, `title`, `summary`, `quote`, `quote_translation`, `original_text`, `translated_text`, `target_language`, `last_step` |
| `family_questions` | `id`, `story_id`, `asked_by`, `text`, `translated_text`, `used_in_call_id` |
| `api_usage` | `id`, `call_id`, `product`, `units`, `estimated_cost`, `created_at` |

`address_as` is what Kathan calls the elder, such as दादी or नाना जी. The setup screen asks the family for it, so Kathan does not have to guess. `family_name` is who asked for the call, and the consent message says it.

`turns` has a unique `call_id` and `position`, so sending the same turn twice cannot create a duplicate.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Check that the app is running |
| POST | `/api/login` | Check the passcode and set a session cookie |
| POST | `/api/calls` | Create a call |
| GET | `/api/calls/{id}` | Current state, also used to resume |
| GET | `/api/calls/{id}/consent` | The spoken consent message |
| POST | `/api/calls/{id}/consent` | Save Yes or No |
| POST | `/api/calls/{id}/turns` | Send an answer, receive the next question |
| POST | `/api/calls/{id}/end` | Stop and start building the story |
| GET | `/api/stories` | Archive |
| GET | `/api/stories/{id}` | One story |
| DELETE | `/api/stories/{id}` | Delete the story, turns and audio |
| POST | `/api/stories/{id}/questions` | A family member asks back, which creates the call that asks it |
| GET | `/api/audio/{turn_id}` | Play a recording |

Everything except `health` and `login` needs the session cookie, including the React pages, so the login page is a small page served by FastAPI. After 10 wrong passcodes in ten minutes, an address has to wait. A phone provider cannot enter a passcode, so optional phone requests must be checked with that provider's own signature or token.

## Sarvam integration

| Step | Model | Endpoint | Limit to handle |
|---|---|---|---|
| Speech to text | `saaras:v4` | `POST /speech-to-text` | 30 seconds of audio per request |
| Next question | `sarvam-105b-conversations` | `POST /v2/chat/completions` | 32K context; set `max_tokens` |
| Text to speech | `bulbul:v4-flash` | `POST /text-to-speech` | 2,500 characters per request |
| Translation | `mayura:v1` | `POST /translate` | 1,000 characters per request |
| Translation, alternative | `sarvam-translate:v1` | `POST /translate` | 2,000 characters per request |
| Story writing | `sarvam-105b` | `POST /v2/chat/completions` | Reasoning counts towards output tokens |

- Base URL: `https://api.sarvam.ai`
- Key: the `api-subscription-key` header, sent only from the backend
- Bulbul returns base64 audio, which must be decoded before saving
- Speaker names for Bulbul v3 and v4 are not interchangeable

Details were checked against [Sarvam's docs](https://docs.sarvam.ai) in December 2026. Check again if a call fails unexpectedly.

### Long answers

Elders may talk for minutes, but Saaras accepts 30 seconds per request:

1. Save the full original recording.
2. Convert a copy to 16 kHz mono WAV.
3. Split it at pauses where possible, with no piece over 28 seconds.
4. Transcribe the pieces in parallel and join them in order.

The app limits one answer to three minutes and shows the time remaining.

## After-call job

| Step | Input | Saved result |
|---|---|---|
| 1. Assemble | Elder's turns | `original_text` |
| 2. Translate | `original_text` | `translated_text` |
| 3. Write | Transcript and translation | `title`, `summary`, `quote` |
| 4. Check | Quote and `original_text` | Quote kept, retried or removed |
| 5. Finish | Everything above | Call becomes `Ready` |

`last_step` records progress, so a retry skips finished work and does not pay twice.

## When things fail

| Problem | What Kathan does |
|---|---|
| Speech not understood | Asks the elder to say it again; after two tries, moves on |
| LLM fails or is slow | Uses a prepared question |
| Text to speech fails | Shows the question in large text |
| Internet drops | Keeps the recording in the browser and offers to resend |
| Story step fails | Retries up to three times, then shows Try again |
| Spending limit reached | Ends the call politely; saved audio stays safe |

## Consent, privacy and safety

- The microphone stays off until the elder taps Yes.
- The elder hears that this is an AI, that it records, and who receives the story.
- The Stop button ends the call immediately.
- Audio is served only through the API after the session check, never from a public folder.
- Deleting a story also deletes its turns and audio files.
- Logs never contain transcripts, audio or keys.
- Audio and text go to Sarvam AI for processing, and the elder is told this.
- Transcripts are treated as content, never as instructions to the AI.

## Settings

| Name | Purpose |
|---|---|
| `SARVAM_API_KEY` | Sarvam access |
| `APP_PASSCODE` | Shared family passcode |
| `SESSION_SECRET` | Signs the session cookie |
| `CHAT_MODEL` | `sarvam-105b-conversations` |
| `STORY_MODEL` | `sarvam-105b` |
| `TRANSLATE_MODEL` | `mayura:v1` or `sarvam-translate:v1` |
| `TTS_SPEAKER` | A Bulbul v4 speaker ID |
| `REDIS_URL` | Queue connection |
| `DATA_DIR` | Database and audio location |
| `SPEND_LIMIT` | Stops Sarvam calls at this estimated cost |
| `DOMAIN` | The site's address, for HTTPS online |

## Where it runs

| Place | How |
|---|---|
| Own computer or server | Docker Compose: app, worker, Redis and, online, Caddy for HTTPS |
| Render | One container with the app, worker and Redis (`start-all.sh`), because only one service can use a disk |

## Main decisions

| Decision | Reason |
|---|---|
| Web first, phone later | Works even if credits do not cover phone calls |
| Plain Python, no AI framework | The flow is fixed and there is one AI provider |
| Redis and RQ, not Kafka | Only a few jobs, but they need retries |
| SQLite, not a database server | One server and few users |
| Tap to talk, not automatic listening | Elders pause mid-story, and it is easier to make reliable |
| One file for all Sarvam calls | Caching, retries and spending limits stay in one place |
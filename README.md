# Kathan

**Preserving family stories, one call at a time.**

Kathan is a voice AI that interviews grandparents in their own language and turns their stories into a translated family archive.

Built for the **Sarvam AI Year-End Hackathon 2026** · Track: **Call Family More** (Resolution 06)

> **Status:** in development, December 25 to 30, 2026. See [Progress](#progress) for what works today.

## Why

Many grandparents have stories their families have never heard. Calls are short, grandchildren may not speak the same language, and nobody writes anything down.

Kathan asks the questions, listens, and keeps the answers. It is there to start family conversations, not to replace them.

## How it works

1. **Set up:** a family member adds the grandparent's name, language and a few topics.
2. **Talk:** Kathan asks a question aloud, listens, and follows up on what the grandparent actually said.
3. **Keep:** the family gets a story page with the original audio, a translation, a summary and a favourite quote.
4. **Ask back:** a grandchild sends a question, and it opens the next conversation.

## Architecture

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

    classDef person fill:#FAEEDA,stroke:#854F0B,color:#412402
    classDef ui fill:#E6F1FB,stroke:#185FA5,color:#042C53
    classDef backend fill:#E1F5EE,stroke:#0F6E56,color:#04342C
    classDef store fill:#EFEFEF,stroke:#5E5E5E,color:#2C2C2C
    classDef ai fill:#EEEDFE,stroke:#534AB7,color:#26215C
    classDef optional fill:#FFFFFF,stroke:#878787,color:#444444,stroke-dasharray:5 5

    class elder,family person
    class callUI,storyUI ui
    class gate,engine,stories,queue,worker backend
    class store store
    class stt,chat,tts,trans,llm ai
    class phone optional
```

Dotted lines show the optional phone call.

The live call and the after-call work are separate. The live part has to be quick, so it only listens, thinks and speaks. Translation and summaries run in the background once the call ends.

## Sarvam AI products

| Product | What Kathan uses it for |
|---|---|
| Saaras v4 | Turning the grandparent's speech into text |
| Sarvam 105B Conversations | Writing the next question during the call |
| Bulbul v4 Flash | Speaking the questions aloud |
| Mayura or Sarvam-Translate | Translating the story for the family |
| Sarvam 105B | Writing the summary and title, and choosing a quote |

## Tech stack

- **Frontend:** React, Vite, Tailwind CSS
- **Backend:** Python, FastAPI
- **Background jobs:** Redis, RQ
- **Storage:** SQLite and a local audio folder
- **Packaging:** Docker Compose

## Consent and privacy

These are the rules Kathan is designed around:

- The grandparent is told that they are speaking to an AI, that the call will be recorded, and who will receive it.
- Nothing is recorded until they agree, and they can stop at any time.
- If a topic is upsetting, Kathan offers to change the subject or stop.
- Quotes must appear in the transcript. Kathan does not invent memories.
- Family recordings are never committed to this repository.
- Audio and text are sent to Sarvam AI for processing. Recordings are stored on the server running Kathan.

## Progress

- [ ] One question and answer by voice
- [ ] Full conversation with follow-up questions
- [ ] Saved recordings and transcripts
- [ ] Translation, summary and quote
- [ ] Family story page and archive
- [ ] Grandchild's question opens the next call
- [ ] Docker Compose setup
- [ ] Phone calls (optional)

## Running it locally

Setup steps will be added with the first working version. You will need a [Sarvam AI](https://www.sarvam.ai) API key. Keep it in a `.env` file, and never commit that file.

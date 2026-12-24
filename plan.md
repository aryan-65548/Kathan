# Kathan: build plan

**Goal:** a voice AI that interviews grandparents in their own language and turns each story into a translated family archive.

**Event:** Sarvam AI Year-End Hackathon, December 25 to 30, 2026
**Track:** Call Family More (Resolution 06)
**Sarvam budget:** 1,097 credits

Related files: [architecture.md](architecture.md) for the design, [prompt.md](prompt.md) for the AI prompts.

## Tech stack

| Layer | Choice | Added in |
|---|---|---|
| Frontend | React, Vite, JavaScript, Tailwind CSS, React Router | Phase 0 |
| Audio capture | Browser MediaRecorder | Phase 1 |
| Backend | Python, FastAPI | Phase 0 |
| Audio conversion | ffmpeg | Phase 1 |
| Sarvam access | `sarvamai` Python SDK | Phase 0 |
| Speech to text | `saaras:v4` | Phase 1 |
| Live questions | `sarvam-105b-conversations` | Phase 1 |
| Text to speech | `bulbul:v4-flash` | Phase 1 |
| Database | SQLite | Phase 2 |
| Audio storage | Local folder | Phase 1 |
| Background jobs | Redis, RQ | Phase 3 |
| Translation | `mayura:v1` or `sarvam-translate:v1` | Phase 3 |
| Summary, title, quote | `sarvam-105b` | Phase 3 |
| Packaging | Docker Compose | Phase 4 |
| Phone calls (optional) | Sarvam Voice Agents | Phase 4 |

**Not using:** Kafka, LangChain, LangGraph, Next.js, Redux, self-hosted models.

## Schedule

| Phase | Date | Result |
|---|---|---|
| 0. Setup | Dec 25 | Empty app runs, repo is public |
| 1. Voice loop | Dec 25 | One spoken question and answer works |
| 2. Conversation | Dec 26 | A natural five-minute call, saved |
| 3. Story | Dec 27 | A finished call becomes a story page |
| 4. Full loop | Dec 28 | Family asks back, app is online |
| 5. Test and demo | Dec 29 | Tested with elders, video recorded |
| 6. Submit | Dec 30 | Submitted early |

Do not start a phase until the previous phase's "Done when" is true.

---

## Phase 0: Setup (Dec 25)

### 0.1 Accounts
- [ ] Confirm Luma registration and note the email used
- [ ] Join the Discord and get the Sarvam API key
- [ ] Ask on Discord: "Can hackathon credits be used for Voice Agents and phone calls?"

### 0.2 Repository
- [ ] Create the public GitHub repo `kathan`
- [ ] Add `.gitignore` covering `.env`, `data/`, `node_modules/` and `.venv/`
- [ ] Add `.env.example` with names only, no real values
- [ ] Commit README.md, plan.md, architecture.md and prompt.md

### 0.3 Skeleton
- [ ] FastAPI app with `GET /api/health`
- [ ] React app that shows the health result
- [ ] Vite proxy from `/api` to FastAPI

**Done when:** both apps start and the page shows that the backend is healthy.

## Phase 1: Voice loop (Dec 25)

### 1.1 Sarvam client
- [ ] Create `sarvam_client.py`, the only file that calls Sarvam
- [ ] Add `transcribe`, `next_question` and `speak`
- [ ] Add timeouts and at most two retries
- [ ] Add a local cache, so repeating a test is free
- [ ] Record the estimated cost of every call

### 1.2 Audio input
- [ ] Big Talk button: tap to start, tap to finish
- [ ] Send the recording to the backend
- [ ] Save the original file before any processing
- [ ] Convert it to 16 kHz mono WAV with ffmpeg
- [ ] Split anything longer than 28 seconds (Saaras REST accepts 30 at most)

### 1.3 One full turn
- [ ] Transcribe, ask one follow-up question, speak it
- [ ] Show four states: ready, listening, thinking, speaking
- [ ] Show a friendly message if a step fails

**Done when:** you speak a sentence in Hindi and hear a relevant follow-up question.

## Phase 2: Conversation (Dec 26)

### 2.1 Setup and consent
- [ ] Setup screen: elder's name, language, topics, who will receive the story
- [ ] Spoken consent message with large Yes and No buttons
- [ ] Keep the microphone off until the elder taps Yes

### 2.2 Conversation engine
- [ ] Remember the conversation so far, topics covered and time used
- [ ] Decide each turn: follow up, change topic or finish
- [ ] Set a time limit, 10 minutes by default
- [ ] Always show a Stop button that ends the call immediately
- [ ] Offer to change the subject if a topic is upsetting
- [ ] Fall back to a prepared question if the LLM fails

### 2.3 Saving
- [ ] Create the SQLite tables from architecture.md
- [ ] Save each turn as it happens
- [ ] Resume the call after a page refresh

### 2.4 Comfort for elders
- [ ] Large text, high contrast, one main action per screen
- [ ] Slightly slower speech, using Bulbul's `pace`
- [ ] A short "hmm, I see" clip if thinking takes over two seconds

**Done when:** a five-minute call feels natural and every turn is saved.

## Phase 3: Story (Dec 27)

### 3.1 Background jobs
- [ ] Add Redis and an RQ worker
- [ ] Queue one job when a call ends
- [ ] Save after each step and resume from the last finished one

### 3.2 Translation
- [ ] Compare Mayura and Sarvam-Translate on one real story, then choose
- [ ] Split text at sentence ends (1,000 characters for Mayura, 2,000 for Sarvam-Translate)

### 3.3 Summary, title and quote
- [ ] Use only facts found in the transcript
- [ ] Check in code that the quote appears word for word in the transcript
- [ ] If the check fails twice, show the story without a quote

### 3.4 Story page and archive
- [ ] Story page with audio, both languages, summary and quote
- [ ] Archive page listing all stories
- [ ] Progress message while the story is being prepared
- [ ] Delete button that removes the story and its audio

**Done when:** you end a call and get a story page you would send to your family.

## Phase 4: Full loop (Dec 28)

### 4.1 Ask back
- [ ] Family can type a question on the story page
- [ ] The question is translated and opens the next call
- [ ] The elder hears who asked it

### 4.2 Docker
- [ ] One image that builds React and serves it through FastAPI
- [ ] Docker Compose with app, worker and Redis
- [ ] Shared volume for SQLite and audio

### 4.3 Go online
- [ ] Deploy to a small server with HTTPS (the microphone needs it)
- [ ] Protect every page and audio file with a passcode
- [ ] Set a hard limit on Sarvam spending

### 4.4 Phone call (optional)
Start only if 4.1 to 4.3 are finished and credits cover it.
- [ ] Get consent by voice at the start of the call
- [ ] Call only people who have agreed beforehand

**Decision point:** if the phone call is not working by the evening of Dec 28, drop it and remove it from the diagram.

**Done when:** a question sent by a grandchild is heard by the elder on the live site.

## Phase 5: Test and demo (Dec 29)

### 5.1 Test with people
- [ ] Try it with two or three elders who have agreed
- [ ] Write down every moment they were confused
- [ ] Fix the three biggest problems only

### 5.2 Demo video
- [ ] Get permission from everyone who is seen or heard
- [ ] Opening: the problem, in one sentence
- [ ] Middle: a real story, with a good follow-up question
- [ ] Ending: the story page, then the grandchild's question being answered

### 5.3 Backup
- [ ] Prepare a sample story, clearly labelled as a sample, for judges
- [ ] Freeze features

**Done when:** the video is finished and a new person can use the site without help.

## Phase 6: Submit (Dec 30)

### 6.1 Final checks
- [ ] README describes only what works
- [ ] A fresh clone runs with the README steps
- [ ] No keys or family recordings in the repo or its history
- [ ] At least 150 credits left for judges

### 6.2 Submission
- [ ] Follow the final instructions on Discord
- [ ] Submit repo, live link and video well before the deadline
- [ ] Keep the site running until winners are announced

---

## Every day

- [ ] Push at least one real commit
- [ ] Post progress, tagging @SarvamAI and @SarvamForDevs
- [ ] Submit the post link and the leaderboard update form
- [ ] Check the credit balance

## Credit budget

| Use | Credits |
|---|---|
| Building and testing | 400 |
| Trying it with elders | 300 |
| Demo recording | 200 |
| Reserve, including judges | 197 |
| **Total** | **1,097** |

## If time runs short, cut in this order

1. Phone call
2. "Hmm, I see" clip
3. Resume after refresh
4. Redis and RQ (use FastAPI background tasks)

**Never cut:** consent, the Stop button, the original audio, the follow-up questions or the story page.
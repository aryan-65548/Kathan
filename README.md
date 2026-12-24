# Kathan
Sarvam AI - Year End Hackathon 2026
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

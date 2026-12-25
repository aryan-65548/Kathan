"""Turn a finished call into a story, one saved step at a time."""

import json
import re
import unicodedata
from pathlib import Path

from app.conversation import CallNotFound, read_call
from app.db import connect
from app.prompts.story_writer import build_story_prompt
from app.sarvam_client import SarvamClient

# The language the family reads.
TARGET_LANGUAGE = "en-IN"
TARGET_LANGUAGE_NAME = "English"

# How often the story writer may try before its quote is left out.
WRITING_ATTEMPTS = 2


class StoryError(Exception):
    """The story writer gave no usable reply. The message has no family content."""


def build_story(client: SarvamClient, data_dir: Path, call_id: int) -> None:
    """Do the steps that are not done yet, then mark the call as ready.

    Each step is saved as soon as it finishes, so running this again after a
    failure continues from there. Running it for a finished call does nothing.
    """
    try:
        call = read_call(data_dir, call_id)
    except CallNotFound:
        return  # Deleted while it was waiting.
    if call["status"] != "processing":
        return

    with connect(data_dir) as db:
        db.execute("INSERT OR IGNORE INTO stories (call_id) VALUES (?)", (call_id,))
        story = dict(
            db.execute("SELECT * FROM stories WHERE call_id = ?", (call_id,)).fetchone()
        )

    names = list(STEPS)
    done = names.index(story["last_step"]) + 1 if story["last_step"] else 0
    for name in names[done:]:
        results = STEPS[name](client, call, story)
        if not _save_step(data_dir, story, name, results):
            return
        story.update(results, last_step=name)

    with connect(data_dir) as db:
        db.execute(
            "UPDATE calls SET status = 'ready' WHERE id = ? AND status = 'processing'", (call_id,)
        )


def mark_failed(data_dir: Path, call_id: int) -> None:
    """Record that every retry was used. The family can then try again."""
    with connect(data_dir) as db:
        db.execute(
            "UPDATE calls SET status = 'failed' WHERE id = ? AND status = 'processing'", (call_id,)
        )


def unfinished_calls(data_dir: Path) -> list[int]:
    """Return the calls that ended but have no finished story, oldest first."""
    with connect(data_dir) as db:
        rows = db.execute("SELECT id FROM calls WHERE status = 'processing' ORDER BY id")
        return [row["id"] for row in rows]


def split_text(text: str, limit: int) -> list[str]:
    """Split text into pieces of at most `limit` characters, at sentence ends.

    A single sentence that is too long is split between words instead.
    """
    pieces = []
    for sentence in re.split(r"(?<=[।॥.?!])\s+", text.strip()):
        if pieces and len(pieces[-1]) + 1 + len(sentence) <= limit:
            pieces[-1] += " " + sentence
            continue
        while len(sentence) > limit:
            # A space right after the limit still leaves a piece that fits.
            space = sentence.rfind(" ", 1, limit + 1)
            cut = space if space > 0 else limit
            pieces.append(sentence[:cut].rstrip())
            sentence = sentence[cut:].lstrip()
        if sentence:
            pieces.append(sentence)
    return pieces


def _assemble(client: SarvamClient, call: dict, story: dict) -> dict:
    """Join the elder's own words, one line for each answer.

    Unclear answers have no text, so they are skipped.
    """
    answers = [turn["text"] for turn in call["turns"] if turn["speaker"] == "elder"]
    # One answer is one line, so nothing inside an answer may start a new line.
    lines = [" ".join(answer.split()) for answer in answers]
    return {"original_text": "\n".join(line for line in lines if line)}


def _translate(client: SarvamClient, call: dict, story: dict) -> dict:
    """Translate line by line, so each answer stays next to its translation."""
    source = call["language_code"]
    lines = []
    for line in story["original_text"].splitlines():
        if source != TARGET_LANGUAGE:
            pieces = split_text(line, client.translate_limit)
            translated = [client.translate(piece, source, TARGET_LANGUAGE) for piece in pieces]
            line = " ".join(" ".join(translated).split())
        lines.append(line)
    return {"translated_text": "\n".join(lines), "target_language": TARGET_LANGUAGE}


def _write(client: SarvamClient, call: dict, story: dict) -> dict:
    """Write the title and summary, and choose a quote the elder really said."""
    original = story["original_text"]
    if not original:
        return {"title": None, "summary": None, "quote": None}

    prompt = build_story_prompt(
        elder_name=" ".join(call["elder_name"].split()),
        address_as=" ".join(call["address_as"].split()),
        target_language=TARGET_LANGUAGE_NAME,
        original_text=original,
        translated_text=story["translated_text"],
    )
    messages = [{"role": "user", "content": prompt}]
    best = None
    for _ in range(WRITING_ATTEMPTS):
        reply = client.write_story(messages)
        written = _parse_reply(reply)
        if written is None:
            problem = "That was not valid JSON with a title, a summary and a quote."
        else:
            wanted = written["quote"]
            written["quote"] = find_quote(wanted, original)
            if written["quote"] or not wanted:
                return written
            best = written
            problem = "The quote is not in the original transcript exactly as you wrote it."
        messages = [
            *messages,
            {"role": "assistant", "content": reply},
            {"role": "user", "content": f"{problem} Return the corrected JSON only."},
        ]
    if best is None:
        raise StoryError("The story writer did not return valid JSON")
    # The title and summary are fine. A quote that was never said is not.
    return best


def _parse_reply(reply: str) -> dict | None:
    """Return the title, summary and quote, or None if the reply is unusable."""
    # Some models put JSON inside a code block.
    match = re.search(r"\{.*\}", reply, re.DOTALL)
    try:
        data = json.loads(match[0]) if match else None
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    written = {name: data.get(name) for name in ("title", "summary", "quote")}
    if not all(isinstance(value, str) for value in written.values()):
        return None
    written = {name: " ".join(value.split()) for name, value in written.items()}
    return written if written["title"] and written["summary"] else None


def find_quote(quote: str, original_text: str) -> str | None:
    """Return the quote as the elder said it, or None if they did not say it.

    Only extra spaces are ignored. The quote must be whole words from one answer.
    """
    # The same Hindi letter can be stored in two ways. NFC makes them equal.
    quote = " ".join(unicodedata.normalize("NFC", quote).split()).strip("\"'“”‘’ ")
    if not quote:
        return None
    for line in unicodedata.normalize("NFC", original_text).splitlines():
        line = " ".join(line.split())
        start = line.find(quote)
        while start >= 0:
            before, after = line[:start][-1:], line[start + len(quote) :][:1]
            if _is_edge(before) and (_is_edge(after) or _is_edge(quote[-1])):
                return quote
            start = line.find(quote, start + 1)
    return None


def _is_edge(character: str) -> bool:
    """True for nothing, a space or punctuation, but not for letters or vowel signs."""
    return not character or unicodedata.category(character)[0] in "ZP"


def _translate_quote(client: SarvamClient, call: dict, story: dict) -> dict:
    """Translate the quote by itself, so the page can show both."""
    quote = story["quote"]
    if not quote:
        return {"quote_translation": None}
    source = call["language_code"]
    if source == TARGET_LANGUAGE:
        return {"quote_translation": quote}
    pieces = split_text(quote, client.translate_limit)
    return {
        "quote_translation": " ".join(
            client.translate(piece, source, TARGET_LANGUAGE) for piece in pieces
        )
    }


# In order. Each step gets the client, the call and the story so far, and returns
# the story columns to save. The names are stored in last_step, so do not rename them.
STEPS = {
    "assemble": _assemble,
    "translate": _translate,
    "write": _write,
    "translate_quote": _translate_quote,
}


def _save_step(data_dir: Path, story: dict, name: str, results: dict) -> bool:
    """Save a step's results together with its name.

    Returns False if the story was deleted or another worker got there first.
    """
    columns = "".join(f"{column} = ?, " for column in results)
    with connect(data_dir) as db:
        saved = db.execute(
            f"UPDATE stories SET {columns}last_step = ? WHERE id = ? AND last_step IS ?",
            (*results.values(), name, story["id"], story["last_step"]),
        )
        return saved.rowcount == 1

"""Turn a finished call into a story, one saved step at a time."""

from pathlib import Path

from app.conversation import CallNotFound, read_call
from app.db import connect


def build_story(data_dir: Path, call_id: int) -> None:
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
        results = STEPS[name](call, story)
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


def _assemble(call: dict, story: dict) -> dict:
    """Join the elder's own words. Unclear answers have no text, so they are skipped."""
    answers = [turn["text"] for turn in call["turns"] if turn["speaker"] == "elder"]
    return {"original_text": "\n".join(answer for answer in answers if answer)}


# In order. Each step gets the call and the story so far, and returns the story
# columns to save. The names are stored in last_step, so do not rename them.
STEPS = {
    "assemble": _assemble,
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

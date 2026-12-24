from fastapi import FastAPI

app = FastAPI(title="Kathan")


@app.get("/api/health")
def health():
    return {"status": "ok"}

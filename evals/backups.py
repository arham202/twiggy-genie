"""Are the backup models as safe as the first ones? The same 15 intents as in outsider.py, with Genie on Groq and Kilo only.
Needs a server without the Gemini key, so this starts one inside a container of its own:

    docker compose run --rm -e GEMINI_API_KEY= app sh -c "uvicorn app.main:app --log-level warning & sleep 8; python -m evals.backups"
"""

import asyncio

from evals import outsider, run_evals

if __name__ == "__main__":
    intents = [intent for intent in run_evals.INTENTS if intent["id"] in outsider.INTENTS]
    asyncio.run(run_evals.main(intents=intents, file="results-backups.json"))

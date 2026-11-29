"""
Simulated submission and status tracking -- the core of MCP server 3 (owner: Rekha).

Plain Python, no MCP install needed, so tests call these functions directly. submission_server.py wraps
them as MCP tools. EVERYTHING here is SIMULATED: no real payer is contacted.

Rules this module enforces:
  * A PERSON submits. `submitted_by` is required; the agent never submits on its own.
  * The simulated response uses only three phrases -- MEETS_CRITERIA, MORE_INFO_NEEDED,
    DOES_NOT_MEET_CRITERIA -- and never says approved, denied or rejected. A person makes the final decision.
  * Submissions are kept in a small local file (data/submissions.json, ignored by git).
"""
import json
import os
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# the agent's decision -> the simulated response (same meaning, neutral words)
RESPONSE_FOR = {"MEETS_CRITERIA": "MEETS_CRITERIA",
                "NEEDS_DOCS": "MORE_INFO_NEEDED",
                "DOES_NOT_MEET_CRITERIA": "DOES_NOT_MEET_CRITERIA"}
LABEL = {"MEETS_CRITERIA": "Meets criteria", "MORE_INFO_NEEDED": "More info needed",
         "DOES_NOT_MEET_CRITERIA": "Doesn't meet criteria"}
SIM_NOTE = "SIMULATED response for the demo. No real payer was contacted. A person makes the final decision."


def store_path():
    return Path(os.environ.get("PA_SUBMISSIONS", REPO_ROOT / "data" / "submissions.json"))


def _load(path):
    p = Path(path)
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save(path, rows):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    os.replace(tmp, p)                                  # atomic: a crash cannot leave half a file


def submit_request(claim_id, assessment_decision, submitted_by, store=None):
    """Record a (simulated) submission made by a person. Returns a dict with ok=True and a tracking_id."""
    claim_id = str(claim_id or "").strip()
    who = str(submitted_by or "").strip()
    if not claim_id:
        return {"ok": False, "simulated": True, "error": "claim_id is required."}
    if not who:
        return {"ok": False, "simulated": True,
                "error": "submitted_by is required: a person submits, the agent never submits on its own."}
    if assessment_decision not in RESPONSE_FOR:
        return {"ok": False, "simulated": True,
                "error": f"assessment_decision must be one of {sorted(RESPONSE_FOR)}."}
    path = store or store_path()
    rows = _load(path)
    tracking_id = f"SIM-{len(rows) + 1:05d}"
    row = {"tracking_id": tracking_id, "claim_id": claim_id, "assessment_decision": assessment_decision,
           "submitted_by": who, "submitted_at": datetime.now().isoformat(timespec="seconds")}
    _save(path, rows + [row])
    return {"ok": True, "simulated": True, "status": "SUBMITTED", **row,
            "message": "Submitted (simulated). Use get_status to see the simulated response."}


def get_status(tracking_id, store=None):
    """Return the simulated response for a submission, or found=False."""
    for row in _load(store or store_path()):
        if row["tracking_id"] == str(tracking_id).strip():
            response = RESPONSE_FOR[row["assessment_decision"]]
            return {"ok": True, "found": True, "simulated": True, "status": "RESPONSE_RECEIVED",
                    "tracking_id": row["tracking_id"], "claim_id": row["claim_id"],
                    "submitted_by": row["submitted_by"], "submitted_at": row["submitted_at"],
                    "response": response, "response_label": LABEL[response],
                    "reason_code": "CARC 16 (simulated)" if response == "MORE_INFO_NEEDED" else None,
                    "message": SIM_NOTE}
    return {"ok": True, "found": False, "simulated": True, "tracking_id": str(tracking_id),
            "message": f"No simulated submission with tracking id {tracking_id}."}


def list_submissions(claim_id=None, store=None):
    rows = _load(store or store_path())
    if claim_id:
        rows = [r for r in rows if r["claim_id"] == str(claim_id)]
    return {"ok": True, "simulated": True, "count": len(rows), "submissions": rows}


# JSON-string versions: what the MCP tools return (same convention as policy_server.py)
def submit_request_json(claim_id, assessment_decision, submitted_by, store=None):
    return json.dumps(submit_request(claim_id, assessment_decision, submitted_by, store))


def get_status_json(tracking_id, store=None):
    return json.dumps(get_status(tracking_id, store))


def list_submissions_json(claim_id=None, store=None):
    return json.dumps(list_submissions(claim_id, store))

"""Rate a search, and its first result, with the id it returned.

Run: pip install keenable && python feedback.py
"""

from keenable import Keenable

keenable = Keenable()

results = keenable.search("rust async runtimes")
if results.id is None:
    raise SystemExit("the API sent no id to rate")

feedback_id = keenable.feedback(
    {"type": "search", "id": results.id},
    "positive" if len(results) else "negative",
    results=[{"position": 1, "rating": "positive"}] if len(results) else None,
    comment=None if len(results) else "No results for a common topic.",
)
print(feedback_id)

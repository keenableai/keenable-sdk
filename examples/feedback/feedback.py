"""Rate a search, and its first result, with the id it returned.

Run: pip install keenable && python feedback.py
"""

from keenable import Keenable

keenable = Keenable()

results = keenable.search("rust async runtimes")
if results.id is None:
    raise SystemExit("the API sent no id to rate")

first = results[0].id if len(results) else None
feedback_id = keenable.feedback(
    {"type": "search", "id": results.id},
    "positive" if first else "negative",
    results=[{"id": first, "rating": "positive"}] if first else None,
    comment=None if first else "No results for a common topic.",
)
print(feedback_id)

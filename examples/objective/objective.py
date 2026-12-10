"""Pass the goal behind a search as `objective`, and keep `query` short.

Run: pip install keenable && python objective.py
"""

from keenable import Keenable

keenable = Keenable()

results = keenable.search(
    "vercel pro seat price",
    objective=(
        "I am comparing hosting costs for a 5-person team; "
        "need the current per-seat price, not older blog posts."
    ),
)

for result in results:
    print(f"{result.url}\n  {result.title}")

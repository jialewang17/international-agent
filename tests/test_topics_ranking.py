"""S0-2D — topic ranking must actually discriminate between candidates.

The old scorer built its haystack as ``theme + category + seed``, so every
seed token matched every candidate: all items scored 1 and the order collapsed
to an alphabetical category sort. The seed is now excluded from the haystack;
the local preset catalogue and category boosts are unchanged.
"""
import json

from tools.story_post_gen import plan_china_story_topics


def _topics(seed: str, n: int = 5):
    return json.loads(plan_china_story_topics.invoke({"seed": seed, "n": n}))


def test_seed_matches_only_relevant_candidates():
    payload = _topics("tea")
    first = payload["topics"][0]

    assert "tea" in first["theme"].lower()
    assert first["category"] == "culture"
    # contract shape stays intact
    assert set(payload) == {"seed", "platform", "platform_style", "topics", "note"}
    assert len(payload["topics"]) == 5


def test_distinct_seeds_produce_distinct_first_topics():
    tea = _topics("tea")["topics"][0]["theme"]
    winter = _topics("winter sports")["topics"][0]["theme"]
    festival = _topics("spring festival")["topics"][0]["theme"]

    assert tea != winter != festival != tea
    assert "winter" in winter.lower()
    assert "spring festival" in festival.lower()


def test_food_seed_keeps_category_boost():
    first = _topics("Xinjiang food")["topics"][0]

    assert first["category"] == "food"


def test_unmatched_seed_still_returns_local_presets():
    payload = _topics("苏绣")

    assert len(payload["topics"]) == 5
    assert all(item.get("theme") and item.get("why") for item in payload["topics"])
    assert "本地策划模板" in payload["note"]
